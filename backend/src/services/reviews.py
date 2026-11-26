from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.constants.workflow import Decision, RunStatus
from src.models.handoff import Handoff
from src.models.review import Review
from src.models.run import Run
from src.services import handoffs
from src.services.runs import latest_review, renumber_against_latest
from src.utils.time import utc_stamp

# 并发批准撞上同一交接序号时的重试上限：重试会重新读取最近一次正式交接。
MAX_APPROVE_ATTEMPTS = 3


def review_info(review):
    return {'run_id': review.run_id, 'decision': review.decision, 'note': review.note,
            'created_at': review.created_at, 'reviewer_id': review.reviewer_id}


def _persist_review(session, run_id, decision, note, reviewer_id):
    review = Review(run_id=run_id, reviewer_id=reviewer_id, decision=decision,
                    note=note, created_at=utc_stamp())
    session.add(review)
    return review


def _returned_note(changes):
    affected = sorted({item['new'] for item in changes.values()})
    return ('并发批准期间正式交接单已切换，系统按最近一次正式交接重新配号，'
            f'变化后的组号为 {"、".join(affected)}，请按新组号重新复核。')


def submit(session, run_id, payload, actor):
    run = session.scalar(select(Run).where(Run.id == run_id))
    if not run:
        raise LookupError('找不到运行')
    if run.status != RunStatus.COMPLETED:
        raise HTTPException(409, '计算必须成功完成后才能复核')
    last = latest_review(session, run_id)
    if last and last.decision == Decision.APPROVED:
        raise HTTPException(409, '该运行已通过复核并生成正式交接单')
    if run.result is None:
        raise HTTPException(409, '运行缺少可复核的分组结果')

    if payload.decision == Decision.REJECTED:
        review = _persist_review(session, run_id, payload.decision, payload.note, actor.id)
        session.commit()
        return review_info(review)

    return _approve_with_retry(session, run, payload.note, actor.id)


def _approve_with_retry(session, run, note, reviewer_id):
    """串行化并发批准：序号唯一约束兜底，冲突后重读最新交接再决定批准或退回。"""
    last_error = None
    for _ in range(MAX_APPROVE_ATTEMPTS):
        try:
            return _approve_once(session, run, note, reviewer_id)
        except IntegrityError as error:
            last_error = error
            session.rollback()
            run = session.get(Run, run.id)
    raise HTTPException(409, '交接单切换冲突，请刷新后重新提交复核') from last_error


def _approve_once(session, run, note, reviewer_id):
    current = handoffs.latest_handoff(session, run.dataset_id)
    current_id = current.id if current else None
    based_on_id = run.baseline_handoff_id

    # 复核期间别的交接单已正式切换：按最近一次正式交接重新配号。
    if current_id != based_on_id:
        result, changes, _ = renumber_against_latest(session, run)
        if changes:
            run.result = result
            run.baseline_handoff_id = current_id
            returned = _persist_review(session, run.id, Decision.RETURNED,
                                       _returned_note(changes), None)
            session.commit()
            raise HTTPException(409, {
                'message': '正式交接单已切换且组号发生变化，已退回复核',
                'review': review_info(returned),
                'changed_bundles': changes,
            })
        # 号码恰好未变，沿用新基线继续批准，保证交接链连续。
        run.result = result
        run.baseline_handoff_id = current_id
        based_on_id = current_id

    sequence = handoffs.next_sequence(session, run.dataset_id)
    # 先用占位 ID 构造快照，落库后回填真实主键，保证快照自包含且不可变。
    pending = Handoff(run_id=run.id, dataset_id=run.dataset_id, sequence=sequence,
                      based_on_handoff_id=based_on_id, snapshot={}, created_at=utc_stamp())
    session.add(pending)
    session.flush()
    pending.snapshot = handoffs.build_snapshot(run, pending.id, sequence, based_on_id)
    _persist_review(session, run.id, Decision.APPROVED, note, reviewer_id)
    session.commit()
    return review_info(latest_review(session, run.id))

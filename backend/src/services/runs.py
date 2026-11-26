import math

from fastapi import HTTPException
from sqlalchemy import exists, select

from src.constants.workflow import Decision, Role, RunStatus
from src.domain.project import SPEC, baseline_from_handoff
from src.models.handoff import Handoff
from src.models.review import Review
from src.models.run import Run
from src.services import handoffs
from src.services.catalog import get_dataset
from src.services.execution import calculate
from src.utils.time import utc_stamp


def latest_review(session, run_id: int) -> Review | None:
    return session.scalar(select(Review).where(Review.run_id == run_id)
                          .order_by(Review.id.desc()).limit(1))


def run_handoff(session, run_id: int) -> Handoff | None:
    return session.scalar(select(Handoff).where(Handoff.run_id == run_id).limit(1))


def run_info(run, review, handoff=None):
    fields = ('id', 'label', 'dataset_id', 'created_at', 'status', 'settings', 'baseline_handoff_id')
    return {**{key: getattr(run, key) for key in fields},
            'decision': review.decision if review else None,
            'handoff_id': handoff.id if handoff else None}


def list_runs(session, actor):
    statement = select(Run).order_by(Run.id.desc()).limit(100)
    if actor.role == Role.VIEWER:
        statement = statement.where(exists().where(Review.run_id == Run.id,
                                                   Review.decision == Decision.APPROVED))
    items = []
    for run in session.scalars(statement):
        items.append(run_info(run, latest_review(session, run.id), run_handoff(session, run.id)))
    return items


def get_run(session, run_id, actor):
    run = session.get(Run, run_id)
    review = latest_review(session, run_id) if run else None
    if run is None or (actor.role == Role.VIEWER and (not review or review.decision != Decision.APPROVED)):
        raise LookupError('找不到可查看的运行')
    return run, review


def validate_settings(settings):
    parameters = {item['key']: item for item in SPEC['settings']}
    if settings.keys() - parameters.keys():
        raise ValueError('存在本项目未定义的运行参数')
    checked = {}
    for key, parameter in parameters.items():
        value = settings.get(key, parameter['default'])
        if not math.isfinite(value) or not parameter['min'] <= value <= parameter['max']:
            raise ValueError(f"{parameter['label']}超出范围")
        if parameter['step'] == 1 and value != int(value):
            raise ValueError(f"{parameter['label']}必须是整数")
        checked[key] = int(value) if parameter['step'] == 1 else value
    return checked


def resolve_baseline(session, dataset_id, requested_id):
    """返回 (基线交接单, 编号基线字典)。指定的交接单必须属于同一台账且已正式生效。"""
    if requested_id is not None:
        handoff = handoffs.get_handoff(session, requested_id, dataset_id=dataset_id)
        if handoff is None:
            raise ValueError('指定的基线交接单不存在或不属于该台账')
        return handoff, baseline_from_handoff(handoff.snapshot)
    handoff = handoffs.latest_handoff(session, dataset_id)
    if handoff is None:
        return None, None
    return handoff, baseline_from_handoff(handoff.snapshot)


def create_run(session, payload, actor):
    dataset = get_dataset(session, payload.dataset_id)
    rows = dataset.rows
    settings = validate_settings(payload.settings)
    baseline_handoff, baseline = resolve_baseline(session, payload.dataset_id,
                                                  payload.baseline_handoff_id)
    created_at = utc_stamp()
    session.rollback()
    result, error = calculate(rows, settings, baseline)
    run = Run(label=payload.label, dataset_id=payload.dataset_id, created_by=actor.id,
              created_at=created_at, settings=settings, result=result, error=error,
              status=RunStatus.FAILED if error is not None else RunStatus.COMPLETED,
              baseline_handoff_id=baseline_handoff.id if baseline_handoff else None)
    session.add(run)
    session.commit()
    return run_info(run, None, None)


def export_table(session, run_id, key, actor):
    run, _ = get_run(session, run_id, actor)
    handoff = run_handoff(session, run_id)
    if handoff is None:
        raise HTTPException(409, '复核通过并生成正式交接单后可下载 CSV')
    for table in handoff.snapshot['tables']:
        if table['key'] == key:
            return table
    raise LookupError('找不到结果表')


def renumber_against_latest(session, run: Run) -> tuple[dict, dict[str, str], dict[str, str]]:
    """并发批准后按最近一次正式交接重新配号。

    返回 (新结果, 旧组号->新组号的变化映射, 刷束编号->新组号)。
    计算确定性保证同一份旧单、同一分组重算得到相同号码。
    """
    latest = handoffs.latest_handoff(session, run.dataset_id)
    if latest is None:
        raise LookupError('找不到可继承的正式交接单')
    baseline = baseline_from_handoff(latest.snapshot)
    dataset = get_dataset(session, run.dataset_id)
    old_codes = {bundle: code for bundle, code in run.result['numbering']['bundle_codes'].items()}
    result, error = calculate(dataset.rows, run.settings, baseline)
    if error is not None:
        raise ValueError(error)
    new_codes = result['numbering']['bundle_codes']
    changes = {bundle: {'old': old_codes[bundle], 'new': new_codes[bundle]}
               for bundle in old_codes if old_codes[bundle] != new_codes[bundle]}
    return result, changes, new_codes

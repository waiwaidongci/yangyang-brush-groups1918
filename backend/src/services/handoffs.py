import copy

from sqlalchemy import select

from src.models.handoff import Handoff


def latest_handoff(session, dataset_id: int) -> Handoff | None:
    """台账当前生效的最新正式交接单。"""
    return session.scalar(
        select(Handoff).where(Handoff.dataset_id == dataset_id)
        .order_by(Handoff.sequence.desc()).limit(1))


def get_handoff(session, handoff_id: int, dataset_id: int | None = None) -> Handoff | None:
    handoff = session.get(Handoff, handoff_id)
    if handoff is None or (dataset_id is not None and handoff.dataset_id != dataset_id):
        return None
    return handoff


def list_handoffs(session, dataset_id: int | None = None):
    statement = select(Handoff).order_by(Handoff.dataset_id.asc(), Handoff.sequence.asc())
    if dataset_id is not None:
        statement = statement.where(Handoff.dataset_id == dataset_id)
    return [handoff_info(item) for item in session.scalars(statement)]


def handoff_info(handoff: Handoff) -> dict:
    snapshot = handoff.snapshot
    return {
        'id': handoff.id,
        'run_id': handoff.run_id,
        'dataset_id': handoff.dataset_id,
        'sequence': handoff.sequence,
        'based_on_handoff_id': handoff.based_on_handoff_id,
        'created_at': handoff.created_at,
        'group_codes': [item['code'] for item in snapshot['numbering']['assignments']],
        'retired_codes': snapshot['numbering']['retired_codes'],
        'retained_bundles': snapshot['numbering']['retained_bundles'],
        'metrics': snapshot['metrics'],
    }


def build_snapshot(run, handoff_id: int, sequence: int, based_on_handoff_id: int | None) -> dict:
    """把运行结果冻结成不可变交接快照。快照自带编号上下文，旧单始终能按原号下载。"""
    snapshot = copy.deepcopy(run.result)
    snapshot['handoff_id'] = handoff_id
    snapshot['sequence'] = sequence
    snapshot['run_id'] = run.id
    snapshot['dataset_id'] = run.dataset_id
    snapshot['based_on_handoff_id'] = based_on_handoff_id
    snapshot['run_label'] = run.label
    return snapshot


def next_sequence(session, dataset_id: int) -> int:
    current = session.scalar(
        select(Handoff.sequence).where(Handoff.dataset_id == dataset_id)
        .order_by(Handoff.sequence.desc()).limit(1))
    return (current or 0) + 1

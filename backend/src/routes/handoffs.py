from fastapi import APIRouter
from fastapi.responses import Response

from src.controllers.dependencies import Actor, Db
from src.services import handoffs
from src.utils.csv_files import write_rows

router = APIRouter(prefix='/handoffs')


@router.get('')
def list_all(session: Db, actor: Actor, dataset_id: int | None = None):
    # 所有登录角色都能看正式交接单：viewer 原本就只看已批准结果。
    return handoffs.list_handoffs(session, dataset_id)


@router.get('/{handoff_id}')
def detail(handoff_id: int, session: Db, actor: Actor):
    handoff = handoffs.get_handoff(session, handoff_id)
    if handoff is None:
        raise LookupError('找不到正式交接单')
    return handoffs.handoff_info(handoff) | {'snapshot': handoff.snapshot}


@router.get('/{handoff_id}/export/{key}')
def export(handoff_id: int, key: str, session: Db, actor: Actor):
    handoff = handoffs.get_handoff(session, handoff_id)
    if handoff is None:
        raise LookupError('找不到正式交接单')
    for table in handoff.snapshot['tables']:
        if table['key'] == key:
            filename = (f'handoff-{handoff.id}-h{handoff.sequence:02d}-{table["key"]}.csv')
            return Response(
                write_rows(table['columns'], table['rows']), media_type='text/csv',
                headers={'Content-Disposition': f'attachment; filename="{filename}"'})
    raise LookupError('找不到结果表')

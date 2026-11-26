from fastapi.responses import Response
from sqlalchemy import select

from src.models.review import Review
from src.services import handoffs
from src.services.reviews import review_info
from src.services.runs import export_table, get_run, run_handoff, run_info
from src.utils.csv_files import write_rows


def report_detail(session, run_id, actor):
    run, review = get_run(session, run_id, actor)
    handoff = run_handoff(session, run_id)
    history = [review_info(item) for item in session.scalars(
        select(Review).where(Review.run_id == run_id).order_by(Review.id.asc()))]
    return {**run_info(run, review, handoff), 'result': run.result, 'error': run.error,
            'review': review_info(review) if review else None,
            'review_history': history,
            'handoff': handoffs.handoff_info(handoff) if handoff else None}


def report_csv(session, run_id, key, actor):
    run, _ = get_run(session, run_id, actor)
    handoff = run_handoff(session, run_id)
    table = export_table(session, run_id, key, actor)
    suffix = f'h{handoff.sequence:02d}' if handoff else str(run_id)
    return Response(write_rows(table['columns'], table['rows']), media_type='text/csv',
                    headers={'Content-Disposition':
                             f'attachment; filename="run-{run_id}-{suffix}-{table["key"]}.csv"'})

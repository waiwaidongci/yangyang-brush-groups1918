from sqlalchemy import inspect, text

from src.config.database import engine
from src.models import account, dataset, handoff, review, run  # noqa: F401
from src.config.database import Base


def _existing_columns(connection, table):
    return {column['name'] for column in inspect(connection).get_columns(table)}


def _migrate_sqlite(connection):
    """对老数据卷做幂等补列与表结构升级，create_all 只负责补缺的表。"""
    tables = set(inspect(connection).get_table_names())
    if 'analysis_runs' in tables and 'baseline_handoff_id' not in _existing_columns(
            connection, 'analysis_runs'):
        connection.execute(text('ALTER TABLE analysis_runs ADD COLUMN baseline_handoff_id INTEGER'))

    if 'reviews' in tables:
        review_columns = _existing_columns(connection, 'reviews')
        # 老结构以 run_id 为单主键且 reviewer_id 非空，需要重建以支持多轮复核与系统退回。
        if 'id' not in review_columns:
            connection.execute(text('ALTER TABLE reviews RENAME TO reviews_legacy'))
            connection.execute(text(
                'CREATE TABLE reviews ('
                'id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,'
                'run_id INTEGER NOT NULL REFERENCES analysis_runs(id),'
                'reviewer_id INTEGER REFERENCES accounts(id),'
                'decision VARCHAR(16) NOT NULL,'
                'note TEXT NOT NULL,'
                'created_at VARCHAR(32) NOT NULL)'))
            connection.execute(text(
                'INSERT INTO reviews (run_id, reviewer_id, decision, note, created_at) '
                'SELECT run_id, reviewer_id, decision, note, created_at FROM reviews_legacy'))
            connection.execute(text('DROP TABLE reviews_legacy'))
            connection.execute(text('CREATE INDEX ix_reviews_run_id ON reviews (run_id)'))


def bootstrap():
    # SQLite 允许在同一连接内先做 DDL 再建表；其它后端仅依赖 create_all。
    if engine.dialect.name == 'sqlite':
        with engine.begin() as connection:
            _migrate_sqlite(connection)
    Base.metadata.create_all(engine)

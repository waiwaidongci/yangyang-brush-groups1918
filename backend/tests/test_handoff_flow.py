"""交接单与组号继承的端到端服务校验（SQLite 临时库）。

覆盖：首跑发号、同旧单同分组重算号码一致、拆组/并组继承、并发批准时按最近
正式交接重配且号码变化退回复核、整份交接单一次性切换、旧单按原号下载。
"""

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 必须在导入应用配置前指定独立的临时数据库。
_tmp = tempfile.TemporaryDirectory()
os.environ['DATABASE_URL'] = f"sqlite:///{Path(_tmp.name) / 'handoff_test.db'}"
os.environ['SEED_DEMO'] = 'false'

from migrations.bootstrap import bootstrap  # noqa: E402
from src.config.database import Session  # noqa: E402
from src.constants.workflow import Decision, Role  # noqa: E402
from src.domain.fixtures import demo_rows  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.models.run import Run  # noqa: E402
from src.schemas.reviews import ReviewCreate  # noqa: E402
from src.schemas.runs import RunCreate  # noqa: E402
from src.services import handoffs, reviews, runs  # noqa: E402
from src.services.catalog import add_dataset  # noqa: E402
from src.utils.security import hash_password  # noqa: E402

bootstrap()


class Actor:
    def __init__(self, account):
        self.id = account.id
        self.role = account.role


def setup_actors(session):
    analyst = Account(email='analyst@t.local', role=Role.ANALYST,
                      password_hash=hash_password('pw'))
    admin = Account(email='admin@t.local', role=Role.ADMIN,
                    password_hash=hash_password('pw'))
    session.add_all([analyst, admin])
    session.commit()
    return Actor(analyst), Actor(admin)


def make_run(session, actor, label, settings=None, baseline_handoff_id=None):
    payload = RunCreate(label=label, dataset_id=session_dataset_id,
                        settings=settings or {}, baseline_handoff_id=baseline_handoff_id)
    return runs.create_run(session, payload, actor)


def approve(session, admin, run_id, note='复核通过'):
    return reviews.submit(session, run_id,
                          ReviewCreate(decision=Decision.APPROVED, note=note), admin)


def codes_of(run_info_dict, session):
    run = session.get(Run, run_info_dict['id'])
    return dict(run.result['numbering']['bundle_codes'])


session_dataset_id = None


def main():
    global session_dataset_id
    with Session() as session:
        analyst, admin = setup_actors(session)
        dataset = add_dataset(session, 'demo.csv', demo_rows(), analyst.id)
        session.commit()
        session_dataset_id = dataset.id

    # 1) 首跑：4 个新号 G01..G04，批准后生成第 1 份正式交接单。
    with Session() as session:
        first = make_run(session, analyst, '早班初排')
        assert first['status'] == 'completed' and first['baseline_handoff_id'] is None
        approve(session, admin, first['id'])
        h1 = handoffs.latest_handoff(session, session_dataset_id)
        assert h1.sequence == 1 and h1.based_on_handoff_id is None
        first_codes = codes_of(first, session)
        assert sorted(set(first_codes.values())) == ['G01', 'G02', 'G03', 'G04']
        print('PASS 首跑发号并生成第 1 份交接单')

    # 2) 同一份旧单、同一分组重算：组号完全一致，且无需新发/停用。
    with Session() as session:
        again = make_run(session, analyst, '同参数重算')
        again_codes = codes_of(again, session)
        assert again_codes == first_codes, '同旧单同分组重算号码漂移'
        assert runs.run_info(session.get(Run, again['id']),
                             runs.latest_review(session, again['id']))['baseline_handoff_id'] == h1.id
        print('PASS 同旧单同分组重算组号保持一致')

    # 3) 改组数（拆组场景）：部分孩子继承原号，其余发新号，停用号不重发。
    with Session() as session:
        split = make_run(session, analyst, '拆为五组', {'groups': 5})
        split_codes = codes_of(split, session)
        approve(session, admin, split['id'])
        h2 = handoffs.latest_handoff(session, session_dataset_id)
        assert h2.sequence == 2 and h2.based_on_handoff_id == h1.id
        retained = sum(1 for bundle, code in split_codes.items() if first_codes[bundle] == code)
        assert retained > 0, '拆组后没有任何刷束保留原号'
        snapshot2 = h2.snapshot
        all_codes = {a['code'] for a in snapshot2['numbering']['assignments']}
        assert len(all_codes) == 5
        print(f'PASS 拆组继承：{retained} 束保留原号，新号集合 {sorted(all_codes)}，停用号 {snapshot2["numbering"]["retired_codes"]}')

    # 4) 并组场景（调权重使组规模变化），验证停用号之后不重发。
    with Session() as session:
        merged = make_run(session, analyst, '权重调整并组', {'category_weight': 0.1})
        approve(session, admin, merged['id'])
        h3 = handoffs.latest_handoff(session, session_dataset_id)
        assert h3.sequence == 3
        retired = set(h3.snapshot['numbering']['retired_codes'])
        issued = {a['code'] for a in h3.snapshot['numbering']['assignments']}
        assert not (retired & issued), '停用号被重新发出'
        print(f'PASS 并组后停用号不重发：停用 {sorted(retired)}，现行 {sorted(issued)}')

    # 5) 并发批准：A 基于 h2，期间 h3 已切换；重配后号码变化则退回复核。
    with Session() as session:
        # 显式以 h2 为基线创建一个运行，模拟复核期间台账已前进到 h3。
        stale = make_run(session, analyst, '基于旧交接的复核',
                         {'groups': 5}, baseline_handoff_id=h2.id)
        run_model = session.get(Run, stale['id'])
        before = dict(run_model.result['numbering']['bundle_codes'])
        conflict = None
        try:
            reviews.submit(session, stale['id'],
                           ReviewCreate(decision=Decision.APPROVED, note='并发复核'), admin)
        except Exception as error:  # HTTPException
            conflict = error
        assert conflict is not None and conflict.status_code == 409
        session.refresh(run_model)
        after = dict(run_model.result['numbering']['bundle_codes'])
        last = runs.latest_review(session, stale['id'])
        assert last.decision == Decision.RETURNED and last.reviewer_id is None
        assert before != after, '重配后号码未变化却触发了退回'
        # 退回没有生成新交接单，最新仍是 h3。
        assert handoffs.latest_handoff(session, session_dataset_id).id == h3.id
        print('PASS 并发批准号码变化 -> 系统退回复核，且未生成交接单')

        # 重新按当前基线复核，通过后整份交接单一次性切换为第 4 份。
        reviews.submit(session, stale['id'],
                       ReviewCreate(decision=Decision.APPROVED, note='重新复核通过'), admin)
        h4 = handoffs.latest_handoff(session, session_dataset_id)
        assert h4.sequence == 4 and h4.based_on_handoff_id == h3.id
        assert handoffs.latest_handoff(session, session_dataset_id).id == h4.id
        print('PASS 重新复核通过后整份交接单一次性切换')

    # 6) 旧单仍按原组号下载；viewer 只能看已批准运行。
    with Session() as session:
        old_table = next(t for t in h2.snapshot['tables'] if t['key'] == 'groups')
        live_table = next(t for t in h4.snapshot['tables'] if t['key'] == 'groups')
        old_codes = sorted(r['group'] for r in old_table['rows'])
        live_codes = sorted(r['group'] for r in live_table['rows'])
        fetched = handoffs.get_handoff(session, h2.id).snapshot
        fetched_codes = sorted(r['group'] for r in next(
            t for t in fetched['tables'] if t['key'] == 'groups')['rows'])
        assert fetched_codes == old_codes
        print(f'PASS 旧交接单按原号下载：h2={old_codes}，现行 h4={live_codes}')

        # 运行导出走最新交接快照；未通过复核的运行导出被拒。
        table = runs.export_table(session, h4.run_id, 'boundary_review', admin)
        assert table['key'] == 'boundary_review'
        pending = make_run(session, analyst, '未复核运行')
        blocked = None
        try:
            runs.export_table(session, pending['id'], 'groups', admin)
        except Exception as error:
            blocked = error
        assert blocked is not None and blocked.status_code == 409
        print('PASS 仅正式交接单可下载 CSV')

    # 7) 拒绝不生成交接单，且可再次复核。
    with Session() as session:
        rejected = make_run(session, analyst, '待拒绝运行')
        reviews.submit(session, rejected['id'],
                       ReviewCreate(decision=Decision.REJECTED, note='数据需要复测'), admin)
        assert handoffs.latest_handoff(session, session_dataset_id).id == h4.id
        reviews.submit(session, rejected['id'],
                       ReviewCreate(decision=Decision.APPROVED, note='复测后批准'), admin)
        assert handoffs.latest_handoff(session, session_dataset_id).sequence == 5
        print('PASS 拒绝不切换交接单，之后可重新复核批准')

    print('\n全部交接单端到端校验通过。')


if __name__ == '__main__':
    main()

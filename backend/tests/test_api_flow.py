"""HTTP 层端到端校验：鉴权、运行/复核/交接单路由与 CSV 下载。"""

import io
import os
import sys
import tempfile
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_tmp = tempfile.TemporaryDirectory()
os.environ['DATABASE_URL'] = f"sqlite:///{Path(_tmp.name) / 'api_test.db'}"
os.environ['SEED_DEMO'] = 'false'

from fastapi.testclient import TestClient  # noqa: E402

from migrations.bootstrap import bootstrap  # noqa: E402
from src.config.database import Session  # noqa: E402
from src.constants.workflow import Role  # noqa: E402
from src.domain.fixtures import demo_rows  # noqa: E402
from src.main import app  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.services.catalog import add_dataset  # noqa: E402
from src.utils.security import hash_password  # noqa: E402

bootstrap()
client = TestClient(app)


def login(role: str) -> str:
    response = client.post('/api/auth/login', json={'email': f'{role}@t.local', 'password': 'pw'})
    assert response.status_code == 200, response.text
    return response.json()['access_token']


def auth(token: str) -> dict:
    return {'Authorization': f'Bearer {token}'}


def main():
    with Session() as session:
        analyst = Account(email='analyst@t.local', role=Role.ANALYST, password_hash=hash_password('pw'))
        admin = Account(email='admin@t.local', role=Role.ADMIN, password_hash=hash_password('pw'))
        viewer = Account(email='viewer@t.local', role=Role.VIEWER, password_hash=hash_password('pw'))
        session.add_all([analyst, admin, viewer])
        session.commit()
        dataset = add_dataset(session, 'api-demo.csv', demo_rows(), analyst.id)
        session.commit()
        dataset_id = dataset.id

    analyst_tok, admin_tok, viewer_tok = login('analyst'), login('admin'), login('viewer')

    # 鉴权：未带令牌拒绝。
    assert client.get('/api/runs').status_code == 401

    # 创建首跑并批准。
    created = client.post('/api/runs', headers=auth(analyst_tok),
                          json={'label': 'API 初排', 'dataset_id': dataset_id})
    assert created.status_code == 201, created.text
    run_id = created.json()['id']
    assert created.json()['baseline_handoff_id'] is None
    assert created.json()['handoff_id'] is None

    # viewer 在批准前看不到该运行。
    pre = client.get(f'/api/runs/{run_id}', headers=auth(viewer_tok))
    assert pre.status_code == 404

    review = client.post(f'/api/runs/{run_id}/review', headers=auth(admin_tok),
                         json={'decision': 'approved', 'note': '复核通过可以交接'})
    assert review.status_code == 201, review.text
    assert review.json()['decision'] == 'approved'

    detail = client.get(f'/api/runs/{run_id}', headers=auth(analyst_tok)).json()
    handoff_id = detail['handoff_id']
    assert handoff_id is not None
    assert detail['handoff']['sequence'] == 1
    assert [h['decision'] for h in detail['review_history']] == ['approved']
    print('PASS 运行创建、复核批准与详情返回交接单')

    # 同分组重算，号码一致。
    again = client.post('/api/runs', headers=auth(analyst_tok),
                        json={'label': 'API 重算', 'dataset_id': dataset_id}).json()
    assert again['baseline_handoff_id'] == handoff_id
    again_codes = client.get(f"/api/runs/{again['id']}", headers=auth(analyst_tok)).json()
    first_codes = detail['result']['numbering']['bundle_codes']
    assert again_codes['result']['numbering']['bundle_codes'] == first_codes
    print('PASS 重算自动以最新交接单为基线且号码一致')

    # 拆组重算并批准，生成第 2 份交接单。
    split = client.post('/api/runs', headers=auth(analyst_tok),
                        json={'label': 'API 拆组', 'dataset_id': dataset_id,
                              'settings': {'groups': 5}}).json()
    client.post(f"/api/runs/{split['id']}/review", headers=auth(admin_tok),
                json={'decision': 'approved', 'note': '拆组复核通过'})
    handoffs_list = client.get('/api/handoffs', headers=auth(viewer_tok),
                               params={'dataset_id': dataset_id}).json()
    assert [h['sequence'] for h in handoffs_list] == [1, 2]
    print('PASS 交接单列表按序号返回，viewer 可查阅')

    # 并发退回：以第 1 份交接单为基线、分组与现行第 2 份不同的运行，在第 2 份生效后批准。
    # 用低类别权重制造不同的分组，保证按最新交接重配后号码必然变化。
    stale = client.post('/api/runs', headers=auth(analyst_tok),
                        json={'label': 'API 并发复核', 'dataset_id': dataset_id,
                              'settings': {'category_weight': 0.1},
                              'baseline_handoff_id': handoff_id}).json()
    before_codes = client.get(f"/api/runs/{stale['id']}", headers=auth(admin_tok)
                              ).json()['result']['numbering']['bundle_codes']
    conflict = client.post(f"/api/runs/{stale['id']}/review", headers=auth(admin_tok),
                           json={'decision': 'approved', 'note': '并发批准'})
    assert conflict.status_code == 409, conflict.text
    payload = conflict.json()['detail']
    assert '退回复核' in payload['message']
    assert payload['review']['decision'] == 'returned'
    assert payload['review']['reviewer_id'] is None
    assert payload['changed_bundles'], '应给出号码变化的刷束'
    stale_detail = client.get(f"/api/runs/{stale['id']}", headers=auth(admin_tok)).json()
    assert stale_detail['review']['decision'] == 'returned'
    assert [h['decision'] for h in stale_detail['review_history']] == ['returned']
    assert stale_detail['result']['numbering']['bundle_codes'] != before_codes
    # 退回未增加交接单。
    assert len(client.get('/api/handoffs', headers=auth(admin_tok),
                          params={'dataset_id': dataset_id}).json()) == 2
    print('PASS 并发批准冲突返回 409 与退回记录，交接单不切换')

    # 重新复核通过，切换为第 3 份。
    client.post(f"/api/runs/{stale['id']}/review", headers=auth(admin_tok),
                json={'decision': 'approved', 'note': '按新号重新复核通过'})
    third = client.get('/api/handoffs', headers=auth(admin_tok),
                       params={'dataset_id': dataset_id}).json()[-1]
    assert third['sequence'] == 3 and third['based_on_handoff_id'] == 2
    print('PASS 重新复核后整份交接单一次性切换')

    # 运行导出与旧交接单导出都可下载，旧单保持原组号。
    run_csv = client.get(f"/api/runs/{run_id}/export/groups", headers=auth(viewer_tok))
    assert run_csv.status_code == 200 and 'text/csv' in run_csv.headers['content-type']
    run_rows = list(csv.DictReader(io.StringIO(run_csv.text.lstrip('\ufeff'))))
    old_csv = client.get(f'/api/handoffs/{handoff_id}/export/groups', headers=auth(viewer_tok))
    assert old_csv.status_code == 200
    old_rows = list(csv.DictReader(io.StringIO(old_csv.text.lstrip('\ufeff'))))
    assert [r['group'] for r in old_rows] == [r['group'] for r in run_rows]
    assert {r['group'] for r in old_rows} <= {'G01', 'G02', 'G03', 'G04'}
    print('PASS 运行与旧交接单均可按原组号下载 CSV')

    # 不存在的表/交接单返回 404；非法基线返回 422。
    assert client.get(f'/api/handoffs/{handoff_id}/export/nope',
                      headers=auth(admin_tok)).status_code == 404
    assert client.get('/api/handoffs/9999', headers=auth(admin_tok)).status_code == 404
    bad = client.post('/api/runs', headers=auth(analyst_tok),
                      json={'label': '坏基线', 'dataset_id': dataset_id,
                            'baseline_handoff_id': 9999})
    assert bad.status_code == 422
    print('PASS 异常路径返回正确状态码')

    # spec 暴露新模块。
    spec = client.get('/api/spec').json()
    assert 'handoffs' in spec['modules']
    print('PASS /api/spec 包含交接单模块说明')

    print('\n全部 HTTP 端到端校验通过。')


if __name__ == '__main__':
    main()

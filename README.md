# 棕刷束规格换模分组

小型传统机器学习后端。K-prototypes 混合数值与类别的分群。提供台账校验与导入、参数校验与同步计算、结果复核和 CSV 导出。完整业务口径见 [BUSINESS.md](BUSINESS.md)。

## 本地运行

```sh
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19346/api/health
curl -fsS http://127.0.0.1:19346/api/spec
```

API 默认监听 `127.0.0.1:19346`。接口文档在 `/api/docs`，机器可读规范在 `/api/openapi.json`。数据保存在 SQLite 具名卷中，`docker compose down` 后仍可使用。服务首次启动会装载模拟业务数据。

| 本地演示账号 | 口令 | 权限 |
|---|---|---|
| `analyst@demo.local` | `Demo-2611!` | 导入数据、运行计算、核对结果 |
| `admin@demo.local` | `Demo-2611!` | 分析员权限及结果复核 |
| `viewer@demo.local` | `Demo-2611!` | 查阅来源、已批准的结果并导出 CSV |

## API 工作流

1. `POST /api/auth/login` 接收带 `email`、`password` 的 JSON。后续业务请求通过 `Authorization: Bearer <access_token>` 鉴权。
2. `GET /api/spec` 查看 CSV 列、参数和结果口径。`GET /api/datasets` 查找演示台账，或用 `POST /api/datasets` 提交带 `name`、`csv` 的 JSON。
3. `POST /api/runs` 提交 `dataset_id`、`label`、可选的 `settings` 和可选的 `baseline_handoff_id`。不传基线时默认继承该台账最新正式交接单的组号；响应包含运行 ID 及最终状态。`GET /api/runs/{id}` 返回业务指标、组号继承对照、复核历史和交接单信息。
4. 负责人调用 `POST /api/runs/{id}/review`，提交 `decision`（`approved` 或 `rejected`）和 `note`。批准会一次性生成不可变的正式交接单；之后可通过 `GET /api/runs/{id}/export/{table_key}` 下载业务表。
5. 组号在正式交接单之间按共同刷束一对一继承：保留原号的刷束总数最多，无重合的组发新号，停用号不再发出。同一份旧单、同一分组重算得到相同组号。
6. 并发批准时按最近一次正式交接重新配号；号码变化会自动退回复核（HTTP 409，决策记为 `returned`），重新复核通过后整份交接单一次性切换。
7. `GET /api/handoffs` 列出正式交接单，`GET /api/handoffs/{id}` 查看快照，`GET /api/handoffs/{id}/export/{table_key}` 让旧交接单始终按当时确认的原组号下载。

## 代码与配置

- `backend/src/domain` 实现数据规范、模拟样本、分组算法和组号继承（`numbering.py`）。
- `backend/src/services` 与 `backend/src/models` 实现台账、计算、用户权限、复核记录与正式交接单。
- `backend/src/routes`、`schemas` 和 `controllers` 提供 FastAPI 接口与输入输出约束。
- `backend/migrations` 和 `backend/scripts` 提供 SQLite 初始化（含老数据卷幂等补列与复核表升级）和可重复执行的演示数据装载。
- `backend/tests` 提供纯 Python 校验：`test_numbering.py`（组号继承算法）、`test_handoff_flow.py`（服务层工作流）、`test_api_flow.py`（HTTP 端到端）。

可在 `.env` 中配置 `BACKEND_PORT`、`SEED_DEMO` 和 `JWT_SECRET`。演示账号、默认签名密钥及模拟台账用于本地验证。启用演示数据也可执行 `docker compose exec -T backend python -m scripts.seed_demo`。

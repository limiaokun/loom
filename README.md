# GreenGate

**AI CI 修复与证据门禁。**

GreenGate 在 GitHub Actions 失败时，先判断这次失败值不值得修：代码、测试、依赖问题才交给本地
Coding Agent；基础设施、权限、flake 先报告或重跑。修完后不是直接 merge，而是开一个带完整证据的
**Draft PR**：

- 失败签名与分类
- Agent / 模型 / 沙箱模式
- prompt hash、执行 attempt、patch sha256
- 测试命令与结果
- 策略判断与人工审批
- 成本与耗时

目标不是“让 AI 自动改代码”，而是**让 AI 改的每一行代码都有证据、有边界、有人签字**。

## 当前状态

已接入第一条真实链路：

- GitHub `workflow_run` webhook 验签与失败接收
- GitHub Actions 失败 job 日志拉取
- 失败分类器（code / test / build / lint / dependency / infra / auth / flaky / unknown）
- Flake / 超时失败自动调用 `rerun-failed-jobs`，不消耗 Agent
- 沙箱策略：`required` 默认 fail-closed；无 Docker 时拒绝执行并记录原因
- 本机 Codex / Claude Code / DeepSeek Harness 执行（可选 Docker 包装），收集 patch
- 测试命令门禁
- 路径策略：禁止 `.git` / `.github/workflows` / `.env` / secrets；高风险路径进入人工审批
- Evidence Bundle（失败签名、patch sha256、测试摘要、策略结论、成本/耗时）
- 推送 `greengate/ci-*` 分支、创建 **Draft PR** 与 Check Run
- SQLite 运行记录、FastAPI API、极简 Runs 控制台、审批 API、`greengate doctor`
- 单元测试

默认 `GREENGATE_SANDBOX_POLICY=required`：本机没有 Docker 时不会静默降级，会返回
`sandbox_unavailable`。本地开发可显式设为 `local`。

## 快速开始

```bash
uv sync --dev
cp .env.example .env
# 至少填 GREENGATE_WEBHOOK_SECRET、GitHub 凭证、GREENGATE_TEST_COMMAND
uv run greengate serve
# http://127.0.0.1:8790
```

本地 Agent 示例（Codex）：

```env
GREENGATE_AGENT_BACKEND=codex
GREENGATE_AGENT_MODEL=auto
GREENGATE_TEST_COMMAND=uv run pytest -q
GREENGATE_AUTO_PROCESS=1
GREENGATE_SANDBOX_POLICY=required
GREENGATE_SANDBOX_IMAGE=greengate-sandbox:latest
```

Magpie/本地网关场景加 `GREENGATE_AGENT_COMMAND=codex`，并确保 Codex 自己的 `CODEX_HOME` 指向已登录配置。

发送测试 webhook：

```bash
uv run python scripts/send_test_webhook.py
```

运行测试：

```bash
uv run pytest
uv run ruff check .
```

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 探活 |
| POST | `/webhook/github` | GitHub webhook（HMAC 验签） |
| GET | `/api/runs` | 最近运行 |
| GET | `/api/runs/{id}` | 运行详情 |
| POST | `/api/runs/{id}/classify` | 用日志分类一次失败 |
| POST | `/api/runs/{id}/process` | 拉日志、分类、执行 Agent、测试、开 Draft PR |
| GET | `/api/runs/{id}/patch` | 读取待审批 patch |
| POST | `/api/runs/{id}/approve` | 批准高风险路径并发布 Draft PR |
| POST | `/api/runs/{id}/reject` | 拒绝待审批运行 |

## 设计文档

- [docs/PRODUCT.md](docs/PRODUCT.md)：定位、非目标、MVP、指标

## License

Proprietary. All rights reserved.

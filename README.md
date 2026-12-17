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
- **对抗性反事实验证**：baseline 3/3 fail、patch 3/3 pass、negative control、test integrity；只有 `allow` 才允许发布
- **required Check**：`GreenGate / verification` 幂等 upsert；allow→success、approval→action_required、block→failure、inconclusive→action_required；`GREENGATE_PUBLIC_URL` 会让 Check 链到 Run 详情；`GREENGATE_CHECK_GITHUB_TOKEN` 可让 Check 发布者与 patch 写入者分离
- 仓库级 `.greengate.yml`：每个仓库可声明测试命令、沙箱、token 预算、验证 runs 和路径策略
- 路径策略：禁止 `.git` / `.github/workflows` / `.env` / secrets；高风险路径进入人工审批
- Token 预算：解析 Agent 用量，超过 `GREENGATE_MAX_TOKENS` 停在 `budget_exceeded`
- 成本统计：`GREENGATE_COST_PER_1K_TOKENS` 估算美元成本，`GREENGATE_MAX_COST_USD` 控预算
- Usage 页面：运行、Draft PR 转化率、token、成本、仓库与失败类型分布
- Draft PR 幂等：已有同 head/base 的 open PR 直接复用，不重复创建
- GitHub Enterprise：支持 `GREENGATE_GITHUB_API_URL` / `GREENGATE_GITHUB_WEB_URL`
- API-only 传输：`GREENGATE_GIT_TRANSPORT=auto|git|api`；github.com:443 被阻断时用 tarball + Git Data API checkout/publish，拒绝 symlink、保留可执行位
- 重跑闭环：workflow 重跑成功后把运行标记为 `resolved`
- 审批令牌：可用 `GREENGATE_APPROVAL_TOKEN` 保护 approve/reject API
- Evidence Bundle（失败签名、patch sha256、测试摘要、策略结论、成本/耗时）
- 推送 `greengate/ci-*` 分支、创建 **Draft PR** 与 Check Run
- MCP server：`greengate mcp` 暴露 `greengate_verify_patch` / `greengate_verify_pr`，可供 Codex/Claude/DSH 直接调用
- SQLite 运行记录、FastAPI API、极简 Runs 控制台、审批 API、`greengate doctor`
- 单元测试

默认 `GREENGATE_SANDBOX_POLICY=required`：本机没有 Docker 时不会静默降级，会返回
`sandbox_unavailable`。本地开发可显式设为 `local`。

## 快速开始

```bash
uv sync --dev
cp .env.example .env
# 至少填 GREENGATE_WEBHOOK_SECRET、GitHub 凭证、GREENGATE_TEST_COMMAND
uv run greengate doctor --repo owner/repo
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

## 反事实验证

Agent 出 patch **之前**，GreenGate 先在 base 上跑 baseline。失败不可复现就直接
`verification_inconclusive`，不消耗 Agent；如果 baseline 有 pass 有 fail，判定 flaky 并请求 GitHub
rerun，同样不烧 Agent。可复现才进入 Agent，出 patch 后重置到 base，执行完整反事实验证：

```bash
uv run greengate verify-patch \
  --repo /path/to/clean-repo \
  --patch /path/to/fix.patch \
  --test-command "uv run pytest -q" \
  --predicate-out verdict.json
```

检查项：

1. baseline：测试命令在 base 上连续失败（默认 3 次）
2. patch：补丁能干净应用
3. patched：打补丁后测试命令连续通过（默认 3 次）
4. negative control：撤销补丁后测试命令重新失败
5. test integrity：补丁不能修改测试文件（默认禁止）

`allow` 返回 `0`，`block` / `inconclusive` 返回 `2`，文件或参数错误返回 `1`。`--repo` 必须是
clean git 仓库；验证器会在结束后恢复工作区。

`--predicate-out` 输出标准 in-toto Statement v1 信封 + GreenGate verification predicate
（`https://greengate.dev/attestation/verification/v1`），不自定义信封。签名应由 trusted verify job
用 cosign/其他 signer 完成，而不是在 agent 运行的 runner 上签。

### Test integrity

默认策略最严格：任何测试文件改动都 `block`。设置 `GREENGATE_ALLOW_TEST_CHANGES=1` 后仍会阻断：

- 删除测试文件或测试函数（Python/JS/Go/Ruby 测试命名）
- 新增 `skip` / `skipif` / `xfail` / `.only` / `@Disabled`
- 断言净减少（删除的断言多于新增）
- 新增恒真断言（`assert True`、`expect(true)` 等）
- snapshot 变更但没有源码变更

格式化、测试重命名、等价断言改写这类高误报情况只记录 `report`，不阻断。它防不住语义级弱化
（例如把断言改得更宽松），所以还需要隐藏测试/人工抽检。

### 验证任意 PR

不只修 CI，也可以直接验证已有 PR：

```bash
greengate verify-pr \
  --repo owner/repo --pr 23 \
  --test-command "uv run pytest -q" \
  --check
```

它拉 PR diff，在 base commit 上跑 baseline/patch/negative/test integrity；`--check` 会把结论写到 PR head
的 `GreenGate / verification`。真实 PR #23 已验证 allow。

也可以让 webhook 自动做：

```env
GREENGATE_AUTO_VERIFY_PR=1
GREENGATE_TEST_COMMAND=uv run pytest -q
```

只处理同仓库 PR（fork PR 跳过），默认关闭；打开后 opened/synchronize/reopened/ready_for_review 会自动
验证并 upsert Check。测试命令优先从 base 分支的 `.greengate.yml` 读取，全局 `GREENGATE_TEST_COMMAND`
只作 fallback；`.greengate.yml` 的 verification runs/negative/allow_test_changes 同样会收紧 PR 验证。

### 设为 required Check

在 GitHub branch protection 或 Rulesets 中，把 status check 设为：

```text
GreenGate / verification
```

语义：

- `allow` → `success`
- `approval_required` → `action_required`
- `block` → `failure`
- `inconclusive` → `action_required`（绝不 success/neutral/skipped）

Check 由 GreenGate App 写入；不要用仓库的 `GITHUB_TOKEN`，否则无法稳定设为 required。

### Pre-PR gate SDK

客户还没接入 required Check 时，可以在 agent harness 提交前直接调用：

```python
from greengate.gate import gate_patch, PatchBlocked

try:
    gate_patch(repo_dir, patch_text, "uv run pytest -q")
except PatchBlocked as exc:
    # 把 exc.result.to_dict() 里的 baseline/patched/negative 反例返回给 agent
    ...
```

`block` 和 `inconclusive` 都会抛 `PatchBlocked`，不会让补丁进入提交/PR。这是 90 天没有客户愿意设
required Check 时的 pivot 入口。

### Pre-PR HTTP gate

同机 agent harness 也可以走 HTTP；**默认关闭**，必须显式配置 token 和仓库根目录 allowlist：

```env
GREENGATE_VERIFY_API_TOKEN=<random>
GREENGATE_VERIFY_ROOTS=/srv/repos,/home/agent/work
```

```bash
curl -sS http://127.0.0.1:8790/api/verify   -H "X-GreenGate-Verify-Token: $GREENGATE_VERIFY_API_TOKEN"   -H "Content-Type: application/json"   -d '{"repo_path":"/srv/repos/api","patch":"...","test_command":"uv run pytest -q"}'
```

这个端点会执行 `test_command`；只应在本机/可信内网使用。未配置 token+roots 时返回 503。

### 签名

`--predicate-out` 只生成 predicate，不签名。签名必须在 trusted job 完成：

```bash
greengate sign-predicate --statement verdict.json --bundle verdict.sigstore.json
greengate verify-predicate --statement verdict.json --bundle verdict.sigstore.json \
  --identity <expected-identity> --issuer https://token.actions.githubusercontent.com
```

不要在 agent/repair job 里给 `id-token: write`。边界和 cosign 验证命令见 `docs/SIGNING.md`；
reusable workflow 模板见 `docs/ACTIONS.md`。

配置：

```env
GREENGATE_VERIFICATION_ENABLED=1
GREENGATE_VERIFY_RUNS=3
GREENGATE_VERIFY_NEGATIVE_RUNS=1
# GREENGATE_ALLOW_TEST_CHANGES=0
```

## 离线校验证据包

导出 Evidence Bundle JSON 后，可离线校验摘要与 patch sha256：

```bash
uv run greengate verify --evidence greengate-run_123.json --patch changes.patch
uv run greengate verify --evidence greengate-run_123.json --patch changes.patch --json
```

校验通过返回 `0`，证据或 patch 不匹配返回 `2`，文件缺失、不可读或 JSON 无效返回 `1`。

## 结果指标与语料

```bash
uv run greengate eval --db .greengate/greengate.sqlite3 --days 30
uv run greengate export-corpus --db .greengate/greengate.sqlite3 --out corpus.jsonl
```

`eval` 统计 verified allow/block、acceptance rate、test-integrity violations、tokens、成本、仓库分布。
`export-corpus` 输出可选的 JSONL：run、verdict、test-integrity 规则、predicate digest、成本和耗时；
不包含原始日志或 patch 文本。这是 per-customer oracle/outcome 资产的起点，不做跨客户默认共享。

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
| GET | `/api/runs/{id}/events` | 运行事件时间线 |
| POST | `/api/runs/{id}/verify-evidence` | 校验证据包与 patch sha256 |
| POST | `/api/runs/{id}/retry` | 重新处理运行 |
| GET | `/api/status` | 配置、分布、Docker 状态 |
| GET | `/api/usage?days=30` | 运行、PR、token、成本聚合 |
| GET | `/api/eval?days=30` | verified allow/block、acceptance、test integrity 违规 |
| GET | `/api/runs/{id}/predicate` | 下载 in-toto statement |
| POST | `/api/verify` | 本机 pre-PR 反事实验证（默认关闭，token + roots） |
| GET | `/health` | 进程与数据库健康检查 |
| GET | `/metrics` | Prometheus 文本指标 |

## 设计文档

- [docs/PRODUCT.md](docs/PRODUCT.md)：定位、非目标、MVP、指标

## License

Proprietary. All rights reserved.

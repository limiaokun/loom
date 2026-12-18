# GreenGate 部署与接入

本文档覆盖从零接入一个 GitHub 仓库的完整步骤：GitHub App、webhook、Agent、沙箱和审批令牌。

## 1. 创建 GitHub App

在 GitHub → Settings → Developer settings → GitHub Apps → New GitHub App：

- **Homepage URL**：你的 GreenGate 地址（本地开发可填 `http://127.0.0.1:8790`）
- **Webhook URL**：`https://<你的域名>/webhook/github`
- **Webhook secret**：生成一个随机值，填入 `GREENGATE_WEBHOOK_SECRET`
- **Subscribe to events**：只勾选 `Workflow run`

权限（Repository permissions）：

| 权限 | 级别 | 用途 |
| --- | --- | --- |
| Actions | Read | 读取 job 与日志、重跑失败 job |
| Contents | Read & write | 克隆仓库、推送 `greengate/ci-*` 分支 |
| Pull requests | Read & write | 创建 Draft PR |
| Checks | Read & write | 创建 Check Run |
| Metadata | Read | 必需 |

创建后：

1. 生成私钥并保存为 `greengate-app.pem`。
2. 安装 App 到目标仓库。
3. 记录 App ID 与 Installation ID。

### 环境变量

```env
GREENGATE_WEBHOOK_SECRET=<random>
GREENGATE_GITHUB_APP_ID=123456
GREENGATE_GITHUB_APP_PRIVATE_KEY_FILE=/path/to/greengate-app.pem
GREENGATE_GITHUB_INSTALLATION_ID=12345678
```

也支持更简单的单仓库 token：

```env
GREENGATE_GITHUB_TOKEN=ghp_xxx
```

`GREENGATE_GITHUB_TOKEN` 需要 `repo`、`workflow`、`checks` 权限。

## 2. 选择 Agent

```env
GREENGATE_AGENT_BACKEND=codex        # codex | claude-code | cursor-agent | deepseek-harness
GREENGATE_AGENT_MODEL=auto           # Codex 自动读取 codex debug models
GREENGATE_TEST_COMMAND=uv run pytest -q
```

Agent 必须能在运行 GreenGate 的用户下直接执行并已登录。GreenGate 会把提示词通过 stdin 传入，不会把 prompt 放在命令行参数里。

凭证通过 allowlist 显式传入：

```env
GREENGATE_AGENT_ENV_ALLOWLIST=DEEPSEEK_API_KEY,CODEX_API_KEY
GREENGATE_AGENT_CLEAR_PROXY=1
```

## 3. 仓库级配置 `.greengate.yml`

每个仓库可以在根目录放 `.greengate.yml`，覆盖全局配置：

```yaml
test_command: "uv run pytest -q"
sandbox: required
max_tokens: 200000
paths:
  forbidden:
    - "infra/prod/**"
  review:
    - "deploy/**"
    - "migrations/**"
```

- `test_command`：该仓库的测试门禁
- `sandbox`：`required` / `preferred` / `local`
- `max_tokens`：单次运行 token 预算
- `paths.forbidden`：永不自动发布
- `paths.review`：进入人工审批
- `verification.runs` / `negative_runs`：只能高于全局值
- `verification.allow_test_changes`：只能关闭，不能在全局禁止时打开
- `skip: true` + `skip_reason`：直接跳过该仓库

配置会从 base 分支读取；YAML 解析失败会返回 `config_invalid`，不会执行 Agent。完整示例见
`docs/greengate.example.yml`。

### 反事实验证

默认开启。Agent 出 patch **之前**先跑 baseline；如果失败不可复现，直接
`verification_inconclusive`；如果有 pass 有 fail，判定 flaky 并请求 GitHub rerun，不调用 Agent。
可复现才进入 Agent，出 patch 后重置到 base，执行：

- baseline：测试命令连续失败 `GREENGATE_VERIFY_RUNS` 次
- patched：打补丁后连续通过 `GREENGATE_VERIFY_RUNS` 次
- negative control：撤销补丁后重新失败 `GREENGATE_VERIFY_NEGATIVE_RUNS` 次
- test integrity：默认禁止 patch 修改测试文件

```env
GREENGATE_VERIFICATION_ENABLED=1
GREENGATE_VERIFY_RUNS=3
GREENGATE_VERIFY_NEGATIVE_RUNS=1
# GREENGATE_ALLOW_TEST_CHANGES=0
```

CLI：

```bash
uv run greengate verify-patch \
  --repo . --patch fix.patch --test-command "uv run pytest -q" \
  --predicate-out verdict.json
```

`--predicate-out` 产出 in-toto Statement v1 + GreenGate predicate。签名由 trusted verify job
（cosign keyless 等）负责，不要在不可信的 agent job 里签。

### Test integrity

默认任何测试文件改动都 block。设置 `GREENGATE_ALLOW_TEST_CHANGES=1` 后仍会阻断：删除测试、
新增 skip/xfail/only、断言净减少、恒真断言、无源码变更的 snapshot。详细规则在
`greengate/test_integrity.py`。

### Pre-PR HTTP gate

```env
GREENGATE_VERIFY_API_TOKEN=<random>
GREENGATE_VERIFY_ROOTS=/srv/repos,/home/agent/work
```

`POST /api/verify` 需要 `X-GreenGate-Verify-Token`，只允许 `repo_path` 位于 roots 下。未配置时 503。
该端点执行 `test_command`，默认关闭；不要暴露到公网。

### Pre-PR gate SDK

未接入 required Check 的客户可以在 agent harness 内调用 `greengate.gate.gate_patch`；block /
inconclusive 会抛 `PatchBlocked`，携带 baseline/patched/negative 反例。详见 README。

### 结果指标与语料

```bash
uv run greengate eval --db .greengate/greengate.sqlite3 --days 30 --json
uv run greengate export-corpus --db .greengate/greengate.sqlite3 --out corpus.jsonl
```

语料默认只导出 metadata，不导出原始日志和 patch 文本。跨客户共享必须另行 opt-in。

### 签名

`greengate sign-predicate --statement verdict.json --bundle verdict.sigstore.json` 调用
cosign `sign-blob`。只在 trusted sign job 使用；agent job 不得有 `id-token: write`。详见
`docs/SIGNING.md`。分发模板见 `docs/ACTIONS.md`。

### 验证任意 PR

```bash
greengate verify-pr --repo owner/repo --pr 23 --test-command "uv run pytest -q" --check
```

用 GitHub PR diff 在 base commit 上做反事实验证；`--check` 写 `GreenGate / verification`。适合把
GreenGate 作为任意 Agent/人类 PR 的 independent gate。

webhook 自动模式：

```env
GREENGATE_AUTO_VERIFY_PR=1
GREENGATE_TEST_COMMAND=uv run pytest -q
```

默认关闭；只处理同仓库 PR，fork PR 直接跳过（避免把不可信 fork 代码自动执行）。测试命令和验证参数
优先从 base 分支 `.greengate.yml` 读取，全局 `GREENGATE_TEST_COMMAND` 作为 fallback。

### Check 发布身份分离

生产环境建议写 patch 的 App 和写 Check 的 App 分开：

```env
GREENGATE_GITHUB_TOKEN=<patch writer token>
GREENGATE_CHECK_GITHUB_TOKEN=<check publisher token>
```

这样 `GreenGate / verification` 不是补丁作者自证；没有单独 token 时仍复用主凭证。

### required Check

在 branch protection / Rulesets 中把 `GreenGate / verification` 设为 required status check。
GreenGate App 必须拥有 `checks: write`。Check 语义：allow→success，approval→action_required，
block→failure，inconclusive→action_required；同名 Check 会幂等更新，不会堆叠。

## 4. Git 传输

默认 `auto`：先走 git clone/push；失败时自动 fallback 到 GitHub tarball + Git Data API。

```env
GREENGATE_GIT_TRANSPORT=auto   # auto | git | api
```

`api` 模式完全不使用 `github.com:443` 的 git 协议，只需要 `api.github.com`。适合企业网络只放行
API、不放行 git 的环境。真实 PR #23 已用该模式跑通（baseline 3/3 fail、patched 3/3 pass、
negative 1/1 fail、required Check success）。publish 会拒绝 symlink，并保留可执行位；agent 工作区的
origin 会移除 token URL，避免测试代码读 `.git/config` 拿到凭证。

## 5. 沙箱

默认 `GREENGATE_SANDBOX_POLICY=required`：Docker 不可用时直接返回 `sandbox_unavailable`，不会静默在宿主机执行。

```env
GREENGATE_SANDBOX_POLICY=required
GREENGATE_SANDBOX_IMAGE=greengate-sandbox:latest
GREENGATE_SANDBOX_NETWORK=none
```

构建镜像：

```bash
docker build -f deploy/sandbox.Dockerfile -t greengate-sandbox:latest .
```

镜像里需要包含你使用的 Agent CLI 和项目测试依赖。Agent 的凭证需要以镜像内配置或 `-e` allowlist 的方式提供；不要挂载宿主机 `$HOME`。

### 镜像 smoke test

`deploy/sandbox.Dockerfile` 由 CI 的 `sandbox` job 每次真实构建并验证。该 job 与 `test` job
并行、互不依赖：镜像构建失败不会掩盖测试结果，测试失败也不会跳过镜像检查。

本地跑同一套检查：

```bash
uv run python scripts/sandbox_smoke.py                       # 构建 + smoke
uv run python scripts/sandbox_smoke.py --skip-build          # 只 smoke 已有本地镜像
```

脚本先用 `deploy/sandbox.Dockerfile` 构建镜像，再用与生产一致的加固参数
（`--network none`、`--cap-drop ALL`、`--read-only`、tmpfs `/tmp`、仓库绑定挂载到 `/workspace`）
在容器内验证四项：

- Python 3 可用（`python3 --version`）
- git 可用（`git --version`）
- 以非 root 用户运行（`id -u` 不为 0）
- `/workspace` 可写

同时确认 Codex CLI 能打印版本。CI 里不注入任何 GitHub 凭证。

沙箱用户是 uid/gid 1000。如果运行 GreenGate 的宿主机用户不是 1000，绑定挂载的仓库对容器内用户
可能不可写；这种情况下用 `docker run --user "$(id -u):$(id -g)"` 覆盖镜像默认用户。

`--read-only` 下容器内 `$HOME` 不可写，`codex` 会打印
`could not create PATH aliases: Read-only file system` 警告，不影响启动；需要持久 Codex 配置时
用 `CODEX_HOME` 指向可写目录或挂载配置卷。

本地开发/验收可以显式降级：

```env
GREENGATE_SANDBOX_POLICY=local
```

## 5. 启动

```bash
uv sync --dev
uv run greengate doctor --repo owner/repo
uv run greengate serve --host 127.0.0.1 --port 8790
```

本地接收 GitHub webhook：

```bash
# 任选一种
smee --url https://smee.io/<channel> --target http://127.0.0.1:8790/webhook/github
cloudflared tunnel --url http://127.0.0.1:8790
```

## 6. 审批令牌

高风险路径（`Dockerfile`、lockfile、`auth/`、`security/` 等）不会自动发布，需要人工批准：

```env
GREENGATE_APPROVAL_TOKEN=<random>
```

启用后，`POST /api/runs/{id}/approve` 和 `POST /api/runs/{id}/reject` 必须带：

```http
X-GreenGate-Approval-Token: <random>
```

控制台会在审批时提示输入令牌。

### API Token

如果服务暴露在可信网络之外，再加一层操作鉴权：

```env
GREENGATE_API_TOKEN=<random>
```

启用后，`process`、`retry`、`classify`、`approve`、`reject`、`verify-evidence`、`patch`、`evidence`
需要：

```http
X-GreenGate-Token: <random>
```

Webhook 不走这个 token，仍使用 GitHub 的 HMAC 签名。控制台会在第一次操作时提示输入并保存在
sessionStorage。绑定非 loopback 地址时如果没有设置 `GREENGATE_API_TOKEN`，`greengate serve`
会拒绝启动。

## 7. 成本控制

```env
GREENGATE_MAX_TOKENS=200000
GREENGATE_COST_PER_1K_TOKENS=0.002
GREENGATE_MAX_COST_USD=1.00
```

Agent 输出中的 token 用量会被解析并写入 Evidence；配置单价后可估算美元成本。超过 token 或成本预算时运行会停在 `budget_exceeded`，不会跑测试、不会推分支、不会开 PR。

## 9. GitHub Enterprise

```env
GREENGATE_GITHUB_API_URL=https://ghes.example.com/api/v3
GREENGATE_GITHUB_WEB_URL=https://ghes.example.com
```

`GREENGATE_GITHUB_WEB_URL` 只用于克隆地址；API 地址用于 REST 调用。GitHub Enterprise 建议使用
`GREENGATE_GITHUB_TOKEN` 或已确认兼容的 App 凭证。

## 8. 仓库白名单

如果 GreenGate 接收多个组织的 webhook，建议限制可触发修复的仓库：

```env
GREENGATE_ALLOWED_REPOSITORIES=acme/api,acme/worker
```

不在白名单内的仓库会返回 `202 ignored: repository_not_allowed`，不会落库、不会执行 Agent。

## 10. 验证

```bash
uv run pytest
uv run ruff check .
uv run greengate doctor --json
```

`doctor --repo` 还会检查 GitHub App 对目标仓库是否具备 `contents`、`pull_requests`、`checks`
write 权限；这能提前发现“能拉日志但开不了 PR/写不了 Check”的配置问题。

## 11. 已知边界

- GreenGate 不会自动 merge；所有 PR 都是 Draft。
- 高风险路径需要人工审批。
- 默认 fail-closed：没有沙箱就不执行修复。
- 当前成本只统计 token；货币成本取决于你的模型/网关计价。

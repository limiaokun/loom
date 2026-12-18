# GreenGate 治理与发布边界

本文档定义 GreenGate 仓库的生产治理基线。核心原则是：**独立 CI 是必需的合并门禁，
`GreenGate / verification` 只能作为有边界的裁决，不能替代独立验证或人工审批。**

## 1. Branch protection / Ruleset

在默认分支（通常是 `main`；若仓库使用 `master`，对默认分支做同样配置）启用 branch
protection 或 Repository Ruleset，至少包含以下设置：

### Pull request 要求

- Require a pull request before merging
- Require approvals：至少 1 人
- Dismiss stale pull request approvals when new commits are pushed
- Require review from Code Owners（仓库存在 `CODEOWNERS` 时）
- Require conversation resolution before merging

### Required status checks

启用 **Require status checks to pass before merging**，并把以下两个 check 都设为 required：

- `test`：GitHub Actions `CI` workflow 的 `test` job。它运行仓库的 lint、格式检查和测试，
  是独立于 GreenGate 的合并门禁，**必须 required**。
- `GreenGate / verification`：GreenGate 写入的有边界 verdict Check。它可以 required，但
  **不得成为唯一 required check**，也不能替代 `test`。

推荐同时启用 **Require branches to be up to date before merging**，确保 required checks
针对合并前的当前 head 运行。

### 其他保护项

- Block force pushes
- Block deletions
- Require linear history（推荐）
- Restrict who can push to matching branches；如保留 admin bypass，必须在仓库设置中明确
  记录可绕过的人员和原因
- 在 Actions 设置中限制允许的 actions，并启用 **Require actions to be pinned to a
  full-length commit SHA**（若 GitHub 套餐支持）

### 自动化配置

`scripts/configure_governance.py` 可以创建或更新默认分支 ruleset，至少保证：

- require pull request
- required status check `test`
- require branches up to date
- block force push / deletion
- 默认不设 bypass actors

先 dry-run 检查：

```bash
python scripts/configure_governance.py --repo owner/name --dry-run
```

确认后使用仓库 admin token 应用：

```bash
GREENGATE_ADMIN_GITHUB_TOKEN=... \
  python scripts/configure_governance.py --repo owner/name
```

团队仓库可加 `--required-approvals 1`。脚本默认只把 `test` 设为 required；
`GreenGate / verification` 是否 required 由仓库按本文档边界人工决定。

### Workflow pin 检查

仓库内远程 action 和 reusable workflow 必须 pin 到 40 位十六进制 commit SHA。使用：

```bash
uv run python scripts/check_workflows_pinned.py
```

该脚本只检查合法 action 位置：`jobs.<id>.uses`（reusable workflow）和
`jobs.<id>.steps[].uses`；不会把 `outputs:`/`with:`/`env:` 下同名的 `uses` 当 action。
对 `@v4`、`@main`、7 位短 SHA、缺少 `@`、空值/非字符串、未 pin 的 reusable workflow
返回非零退出码，并在错误中点名文件、行号和 action。注释/`run:` 文本不会误报。
本地 action（`./...`）豁免；`docker://...@sha256:<64-hex>` 允许，`:tag` 视为未 pin。
CI 已执行 `uv run python scripts/check_workflows_pinned.py`，PR 不通过该检查不得合并。

## 2. `GreenGate / verification` 的有边界裁决

`GreenGate / verification` 是 GreenGate 对**单个 patch** 发布的 Check Run，语义固定为：

- `allow` → `success`
- `approval_required` → `action_required`
- `block` → `failure`
- `inconclusive`（verification enabled）→ `action_required`
- verification 未启用或未满足 allow 的兼容路径 → `neutral`

`neutral` **不构成 pass**，不得作为唯一 required check；required check 必须同时包含
GitHub Actions 的 `test`。`GreenGate / verification` 只有在 verification enabled 且
`allow` 时才是 `success`。

同名 Check 会幂等 upsert，不堆叠多个历史 Check。

### 它判什么

- patch 是否能干净应用到 base commit
- base 上配置的测试命令是否稳定失败
- 应用 patch 后同一测试命令是否稳定通过
- 回退 patch 后测试是否重新失败（negative control）
- test integrity：是否修改测试、削弱断言、增加 skip/only、修改 snapshot 等
- 路径策略与人工审批状态（高风险路径进入 `approval_required`）
- 证据摘要、patch sha256 与 predicate digest 是否可复算

### 它不判什么

- **不替代独立 CI 的 `test` check**：`allow` 只表示“配置的测试命令 + 反事实验证通过”，
  不表示完整测试套件、lint、格式检查或其他 CI 步骤都通过。
- **不是独立审计**：如果写 patch 的身份同时发布 Check，或客户测试/runner 可篡改
  verdict 产物，`GreenGate / verification` 只是自证或有边界的裁决。签名只证明 sign job
  看到的 verdict，不证明测试诚实。
- 不判断测试是否覆盖全部需求，不证明代码没有回归、安全漏洞、性能问题或依赖风险。
- 不替代人工代码审查、发布审批、分支保护或 `CODEOWNERS` 审核。
- 不保证环境、缓存、网络或第三方依赖未被污染。

因此，`GreenGate / verification` 的 `allow` 只能作为合并证据之一；required check 必须
同时包含 GitHub Actions 的 `test`。

## 3. `GREENGATE_CHECK_GITHUB_TOKEN` 与职责分离

生产环境应把 **patch writer** 和 **check publisher** 拆成两个身份，避免 patch 作者给自己
签发 `GreenGate / verification`：

| 身份 | 配置 | 最小权限 | 用途 |
| --- | --- | --- | --- |
| Patch writer | `GREENGATE_GITHUB_TOKEN` 或 GitHub App 安装令牌 | `contents: write`、`pull_requests: write`、`actions: read`（启用失败重跑时需 `actions: write`）、`metadata: read` | 克隆仓库、读取 Actions job/日志、推送 `greengate/ci-*` 分支、创建 Draft PR |
| Check publisher | `GREENGATE_CHECK_GITHUB_TOKEN` | `checks: write`、`metadata: read` | 只创建/更新 `GreenGate / verification` Check Run |

权限差异的重点：

- Patch writer **不应拥有 `checks: write`**；它不能发布 gate 类 Check。
- Check publisher **不应拥有 `contents: write`、`pull_requests: write` 或 `actions: write`**；
  它不能改代码、推分支或创建 PR。
- 两个身份应是不同的 GitHub App 安装或最小权限 token；仅在环境变量里复制同一个 token
  不构成职责分离。
- 不要用仓库的 `GITHUB_TOKEN` 发布 required Check：它按 workflow run 生命周期签发，
  无法稳定代表独立 publisher。

实现边界：

- `greengate/github.py` 的 `check_client_for_repository` 优先读取
  `GREENGATE_CHECK_GITHUB_TOKEN`；未设置时回退到主凭证。因此生产环境必须显式设置该变量，
  并验证实际 Check 的发布者身份。
- 当前 runner 的 workflow-run 修复与审批路径通过独立 check client 发布 Check；其他直接
  调用方（例如 `verify-pr --check` 或调用方自建的 client）仍可能使用传入的主 client。
  部署时应审计所有发布 `GreenGate / verification` 的入口，确保它们使用独立 publisher。
- `GREENGATE_GITHUB_TOKEN`、`GREENGATE_CHECK_GITHUB_TOKEN` 和任何 secrets 都不得提交到
  仓库；只通过环境变量或密钥管理注入。

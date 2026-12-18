# Multica 三角色工作流

这套工作流已经在 Multica workspace “北极星” 中实际创建并跑过一次，不是设计稿。

## 已创建对象

| 对象 | ID | 说明 |
| --- | --- | --- |
| Workspace | `21827933-a1e6-420e-8c13-48578818b24f` | 北极星 / `polaris-5g8s` |
| Project | `4d427f57-9f60-4208-8e6d-8e90448ba41a` | GreenGate |
| Agent Claude | `4cc6b158-183f-4ecd-8c3a-e68416d7d550` | 规划与裁决；绑定 Claude runtime |
| Agent Codex | `0dd08abc-1b49-4923-99b1-9c46979acc36` | 实现与最小性复算；绑定 Claude runtime |
| Agent DSH | `feef9e5a-4415-4b72-820f-e8f47d01b3f7` | 对抗审查；原绑 Deveco，卡住后切到 Claude runtime |
| Squad | `acdb05a2-021f-4223-ac53-fb6888fd02c9` | GreenGate 三角色评审；leader=Claude |
| Autopilot | `224d4d53-4a75-419a-97d7-0f04dd04aa9c` | 手动触发，execution_mode=create_issue |
| Issue | `POLA-1` / `01a284c0-8bb1-710f-b3fa-88edb75de264` | 第一次三角色评审 |

## 工作流

```text
Autopilot trigger
  → 创建 issue，assignee=squad
  → Claude leader 冻结 base SHA / repro command / oracle / negative control
  → @Codex 独立复算 patch 最小性（不引用 leader 结论）
  → @DSH 攻击假绿/漏测/snapshot/stale base/信任根
  → Claude 汇总 allow/block；block 必须给可执行反例
  → allow 才允许 required Check 通过
```

## 真实运行记录

第一次触发后：

- Claude leader 独立复现：base fail 3/3、patched pass 3/3、回退 fail 3/3；指出两个信任根问题：
  - `GreenGate / verification` 由写 patch 的同一方创建，自证不能当独立证据
  - `greengate-demo/failing` 未开 branch protection，required Check 目前是流程约定
- Codex 独立复算：
  - base tree `d337172a535d` 500 entries → head tree `8c075b1b6395` 501 entries
  - 仅新增 `greengate_demo.txt`，blob `f6499606c012...`，无修改/删除
  - `.github/workflows/ci.yml` 两侧 blob 完全一致
  - 最小性：路径唯一、条目数下界 1、PR 恰好 1 新增
- DSH 首次在 Deveco runtime 上长时间无输出，task 已取消；切到 Claude runtime 后重新排入审查 task。

## 真实 Runtime（已注册）

Linux daemon 注册了独立 runtime：

| Provider | Runtime ID | 绑定 Agent |
| --- | --- | --- |
| Claude Desktop | `5aeaa712-2fb3-47aa-9536-b8a4997d7a74` | Claude · 规划与裁决 |
| Codex Linux | `2f5b680a-6a3e-406e-b1e9-46fff31a736c` | Codex · 实现与重构 |
| DSH Linux | `15319739-854d-4830-9b6e-21c438752192` | DSH · 对抗审查 |

启动 daemon（在持久机器上）：

```bash
export MULTICA_WORKSPACE_ID=21827933-a1e6-420e-8c13-48578818b24f
export CODEX_HOME=/path/to/codex-home
export DSH_HOME=/path/to/dsh-home
export MULTICA_DSH_PATH=/path/to/dsh
multica --profile gg-multica daemon start \
  --device-name gg-linux --runtime-name "GreenGate Linux" --max-concurrent-tasks 3
```

DSH 注册注意：Multica DSH runtime bundle `@multica-ai/dsh-runtime@0.2.1-private.1` 要求 DSH
`>=0.2.2-rc.1 <0.3.0`。安装 manifest 时必须从 profile 的 `dsh.profile.bundles` 移除
`@deepseek-ai/dsh-headless`，否则 `--probe` 会被 headless app 拒绝；移除后 probe 返回
`{"v":1,"type":"probe","runtime":"dsh","protocol_version":1}`。

## POLA-3：真实三 runtime 终裁

真实运行结果：

- Claude leader：独立复现 base fail 3/3、head pass 3/3、负控 notfixed/fixedx fail。
- Codex：独立 tree diff，仅 `greengate_demo.txt`，minimal=true。
- DSH：stale base PASS、workflow blob 未污染、patch 最小。
- Claude 终裁：**ALLOW**（patch 级）。

终裁给出的 3 条治理项（不阻断 PR #23）：

1. workflow 的第三方 action 全部 pin 到 40 位 commit SHA。
2. 开 branch protection/ruleset，把 `test` 设为 required check，不要只靠口头约定。
3. 职责分离：写 patch 的 bot 不应同时发布 gate 类 Check；`GreenGate / verification` 自证 check
   不能作为独立放行证据。独立证据应取 GitHub Actions 的 `test` check 或独立 verifier。

POLA-3 issue 状态：`in_review`。Multica 工作流本身已验证可用。

## POLA-4：生产化收尾（已完成）

- Codex 在 `local_directory` worktree 中实现 `docs/GOVERNANCE.md`、`scripts/check_workflows_pinned.py` 和测试。
- DSH 首轮真实审查发现 4 个阻断：GOVERNANCE 的 neutral 语义与代码矛盾、pin 脚本误报 `outputs.uses`/`with.uses`、空/非字符串 `uses` 漏报、契约边界/证据缺失。
- Claude leader 冻结 v2：只改文档语义、收敛扫描位置、空值 fail-closed、允许 workflow pin、回滚非必要 verifier 改动。
- 修复 commit `16ef6a0`：
  - GOVERNANCE 明确 `neutral` 不构成 pass，required check 必须包含 `test`
  - pin 只扫 `jobs.<id>.uses` / `steps[].uses`，空值/非法值非零并带行号
  - docker digest 允许、tag 拒绝；YAML merge key 支持
  - CI 执行 pin check；新增 8 个测试
- DSH 真实 0.2.2 headless 复验：`VERDICT: ALLOW`，165 tests、20 pin tests、ruff/pin 全绿。
- **POLA-4 状态：done**。

### 已知故障：DSH `multica_apps` unauthorized

现象（POLA-4，2026-12-18 07:30 UTC）：

```text
DSH_RUNTIME_ERROR: mcp-client(multica_apps): initial connection or tool synchronization failed:
Error POSTing to endpoint: unauthorized
```

根因（按 Multica v0.16.1 源码与 daemon 日志核实）：

1. Multica 服务端 `connectedapps.AuthorizeOverlay` 给每个 task 的 `multica_apps` MCP 条目签发
   任务级 `mca_` 令牌（`token.go: VerifyTaskToken`）。
2. `gateway.go` 的 `loadRun` 要求 task 状态是 `dispatched` 或 `running`，否则一律返回 401。
3. 本次 task 在 07:30:37 被 daemon 领取；07:30:47.758 DSH 进程因 MCP 初始化失败退出；
   07:30:47.771 服务端记录 `task reached terminal state server-side ... status=cancelled`。
   即 DSH 启动时 task 已不是 active，`multica_apps` 必然 401。
4. DSH runtime bundle（`@multica-ai/dsh-runtime` 的 `mcpConfig`）把
   `failOnStartupError` 硬编码为 `true`；DSH 0.2.2 的 `mcp-client` 遇到任一 MCP 401 就抛出
   `DSH_RUNTIME_ERROR`，整次运行失败。GreenGate MCP 本身正常（本地 `greengate mcp` 可
   initialize / tools/list）。

这不是 GreenGate 的 MCP 注册问题，也不是 DSH 模型凭证问题。

规避/修复方向：

- 生产机不要让 daemon 跨调用被清理；用 `multica daemon autostart enable` 保持在线，避免
  task 被服务端判 offline/cancelled 后 daemon 才启动 DSH。
- 给 DSH runtime bundle 打补丁：把 `mcpConfig` 的 `failOnStartupError` 改为
  `false`，让可选 MCP 失败时降级而不是杀死整次运行。补丁见
  `deploy/patches/dsh-runtime-fail-on-startup.patch`。

  推荐直接用安装器（自动下载、打补丁、构建、装 profile、移除 `dsh-headless`、跑 probe）：

  ```bash
  uv run python scripts/install_dsh_runtime.py \
    --dsh /path/to/dsh \
    --dsh-home /path/to/dsh-home
  ```

  手动方式作为 fallback：

  ```bash
  git clone https://github.com/multica-ai/dsh-multica-runtime /tmp/dsh-multica-runtime
  cd /tmp/dsh-multica-runtime
  git apply /path/to/greengate/deploy/patches/dsh-runtime-fail-on-startup.patch
  pnpm install && pnpm build
  dsh plugin --profile multica add /tmp/dsh-multica-runtime
  ```
- 不要把「同一 issue 上重复 @ 同一 agent」当作重试；Multica 会把旧 task 合并/取消。
- 需要人工确认 DSH 结果时，直接使用 `dsh --profile review` 或 `greengate verify-*`，不要
  依赖已取消 task 的 MCP 会话。

补丁实测（2026-12-18，DSH 0.2.2-rc.5 + bundle 0.2.1-private.1）：

- 假 MCP server 固定返回 HTTP 401，`mcp_servers` 指向它。
- 未打补丁（`failOnStartupError: true`）：DSH 输出
  `{"type":"result","status":"failed","error":{"code":"DSH_RUNTIME_ERROR",
  "message":"mcp-client(fake401): initial connection or tool synchronization failed:
  Version negotiation failed: the server requires authorization (HTTP 401)"}}`，exit 1。
- 打补丁（`failOnStartupError: false`）：DSH 继续运行，模型返回 `OK`，
  `status=completed`，exit 0；假 MCP 被请求 2 次但不阻断任务。
- 复验命令：`dsh --profile multica --probe` 返回
  `{"v":1,"type":"probe","runtime":"dsh","plugin_version":"0.2.1-private.1","protocol_version":1}`。

### 沙箱限制

Linux Multica daemon 在工具调用结束时会被清理，跨调用长任务会报
`daemon restarted while task was in flight`。生产环境需在持久机器运行
`multica daemon autostart enable`；本轮最终验收用真实 DSH headless 完成。

## MCP 工具接入

GreenGate 以 stdio MCP server 注册为 workspace library `greengate`（id
`4a62ad3b-1d2e-4d44-a425-867e27dca609`），已绑定到 Codex / DSH Agent：

- `greengate_verify_patch`：对 clean repo + patch 做 baseline/patched/negative/test integrity
- `greengate_verify_pr`：对已有 GitHub PR 做反事实验证，可选写 `GreenGate / verification`

启动命令：

```bash
greengate mcp
```

Agent 在任务里可以直接调用该 MCP 工具，而不是只在 issue 里引用 GreenGate 结论。Claude Desktop
runtime 在 Windows，访问不到 Linux 沙箱路径，暂未绑定。

## 触发方式

```bash
export MULTICA_TOKEN=...
export MULTICA_WORKSPACE_ID=21827933-a1e6-420e-8c13-48578818b24f
export MULTICA_WORKSPACE_SLUG=polaris-5g8s
export MULTICA_AUTOPILOT_ID=224d4d53-4a75-419a-97d7-0f04dd04aa9c
uv run python scripts/multica_trigger.py
```

Token 仅存于本地环境，不写入仓库。`scripts/multica_trigger.py` 会触发 Autopilot，并可选轮询 issue 评论与 task 状态。

## 与 GreenGate 的关系

Multica 是编排层，GreenGate 是验证层：

- Multica 负责拆任务、并行派发、保留讨论记录。
- GreenGate 负责 base SHA 冻结、反事实验证、test integrity、required Check、predicate。
- Multica 的 allow 结论必须带 GreenGate predicate digest；没有 digest 的结论不进入发布路径。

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

## Runtime 现实

Multica 当前 workspace 只有两个在线 runtime：

- `Claude (mimo)`：Claude Code
- `Deveco (mimo)`

Codex/DSH 的真实 runtime 没有在线，所以三个 Agent 目前是“角色 Agent”，绑定到可用 runtime。要让它们真正执行各自 CLI，需要先把 Codex/DSH runtime 注册到 Multica daemon（本地 CLI 或自托管 daemon），再更新 Agent 的 `runtime_id`。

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

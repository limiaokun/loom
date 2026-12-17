# GreenGate — 产品定义

## 一句话

> GitHub Actions 失败时，用本地 Coding Agent 修到测试通过，并交付一个带完整证据的 Draft PR。

不是团队工作台，不是模型网关，也不是自动合并机器人。

## 用户

- 10～200 人的研发团队，GitHub Actions 是主要 CI。
- 已经在用 Claude Code / Codex / Cursor 等本地 Agent。
- CI 红了之后要花 20 分钟到几小时定位；flake、依赖、环境失败混在一起。
- 不放心让 AI 直接 merge，也不放心把仓库和凭证交给 SaaS。

## 核心流程

```text
workflow_run failed
  → 拉取失败日志
  → 分类：code / test / build / lint / dependency / infra / auth / flaky
  → 需要时先 rerun 判断 flake
  → 代码类问题：本地 Agent 在沙箱里复现、修改、跑测试
  → 生成 Evidence Bundle
  → 开 Draft PR + Check Run
  → 人工审查
```

## 关键差异

1. **先判断再修**：不是所有红色都值得开 Agent。基础设施、权限、flake 走报告/重跑。
2. **默认沙箱**：本地 CLI 也进容器；只挂载仓库、断网、凭证 allowlist。
3. **证据包**：失败签名、日志摘要、Agent/模型、prompt hash、attempt、patch sha256、
   测试结果、策略判断、成本、耗时。
4. **Draft-only**：AI 没有 merge 权；高风险路径必须人工审批。

## 非目标

- 团队看板、聊天、项目/需求/计划、Workflow、Skills 市场。
- 自动 merge、自动部署。
- 托管用户凭证或转售模型。
- 第一版支持所有 CI：先做 GitHub Actions。

## 当前进度

- M1 已完成：webhook、失败分类、Evidence、Runs 控制台。
- M2 已完成：GitHub 日志、Codex/Claude/DSH 执行、测试、Draft PR、Check Run。
- M3 已完成：沙箱 fail-closed、flake rerun、路径策略/审批、doctor、审批控制台。
- 仍缺：真实 GitHub App 仓库试点、Docker 沙箱镜像构建、成本采集、Check Run 细节。

## MVP 验收

- 一个真实仓库的失败 workflow → Draft PR。
- 失败分类准确，至少能区分 flaky / auth / infra / test。
- 证据包可独立校验（JSON + sha256）。
- 沙箱默认开启；未隔离时明确失败，不静默降级。
- 单任务成本/耗时可见。
- 人工不介入时，绝不 merge。

## 指标

- 首次安装到第一个 Draft PR 的时间。
- CI 失败分类准确率。
- 修复后测试通过率。
- Draft PR 人工接受率。
- 每个已修复失败的耗时与成本。
- 误开 PR 率（不该修却修了）。

## 路线图

1. **M1**：webhook、失败分类、Evidence、Runs 控制台（本仓库当前骨架）。
2. **M2**：GitHub App 日志拉取、Codex/Claude 执行、沙箱、Draft PR。
3. **M3**：flake rerun、审批、Check Run、成本账本。
4. **M4**：安装包、doctor、真实仓库试点。

方向辩论与取舍见 `docs/DIRECTION.md`；三方五轮辩论见 `docs/DEBATE_5R.md`。

当前已开始落地“对抗性反事实验证器”：`greengate/verifier.py` + `greengate verify-patch`。

三方五轮辩论（Claude/Codex/DSH）见 `docs/DEBATE_5R.md`。

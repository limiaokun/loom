# GreenGate 方向辩论与决策

日期：2026-12-17  
参与者：Claude、Codex（对等辩论，非代码任务）  
输入：当前 GreenGate 代码与真实 Draft PR，GitHub 生态数据（2026-12-17）

## 一句话结论

**GreenGate 应该是 GitHub 原生的“确定性 CI 失败修复验证层”：只修可复现失败，用可信 oracle 和签名证据证明补丁真的修好且没有作弊，并把每次结果沉淀为跨仓库修复数据集。**

它不是通用 coding agent，不是自建 sandbox，也不是合规平台。

## 辩论过程

### Codex 第一轮：砍到只剩验证层

Codex 的立场：

- Agent runtime、sandbox、通用分类器、独立 dashboard、自定义 evidence 格式、policy DSL、PR 创建栈，全部砍掉或集成。
- 楔子不是“修 CI”，而是“证明补丁真的复现并修好了这次失败，且没有越过仓库边界”。
- 复用 in-toto/SLSA/cosign、GitHub Rulesets/Environments/CODEOWNERS、reviewdog、Renovate/Dependabot。
- 首客：10–50 名工程师、20+ GitHub 仓库、无强合规采购。
- 6 个月拿不到 5 个设计伙伴，就转向或关掉。

### Claude 反驳：四刀不能全砍

Claude 的立场：

- 同意不做通用 agent、不做 flaky 大盘、复用 PR/Check API。
- 但不能砍掉薄的 Repair Queue：审批、证据查看、拒绝/重跑是组织用户的刚需。
- Evidence 不该“别造格式”，而是“别造信封，定义 predicate”：用 in-toto 作为信封，定义 GreenGate 的修复正确性 predicate，用 cosign 签名。SLSA 证明构建来源，不证明补丁正确。
- 保留 pre-flight path policy。GitHub Rulesets/Environments 管的是合并/部署/job 审批，发生在 Agent 已经执行之后；预检要在 Agent 动手前拦住 `.env`、`.github/workflows`、secrets。
- 不自研 sandbox，但应使用 GitHub-hosted ephemeral runner 作为执行环境：GitHub App 收到失败 → repository_dispatch 到客户仓库的 repair workflow → agent 在 GitHub runner 上执行 → 上传 patch/evidence → GreenGate 验证并开 Draft PR/Check。这样不用维护 Docker 镜像和 runner 池。
- 首客应是有审计压力的平台团队（SOC2/ISO 27001 阶段，5–20 名平台工程师），不是无合规的 10–50 人团队——那是 CodeRabbit/Sweep/Copilot 的腹地。

### Codex 第二轮：承认四点，反击一点

Codex 承认：

- 薄 Repair Queue 成立，不做 workspace。
- in-toto predicate + cosign 比自造 envelope 对。
- 预检 path policy 必须早于执行，Rulesets/Environments 是后置门。
- GitHub-hosted runner 替代自建 runner pool 对；合规压力平台团队 ICP 更准。

Codex 的反击：

- Claude 最弱的点是“predicate + approval chain 就是护城河”。签名谓词是格式，GitHub 审批链是租来的分发，两者都可能被吸收。
- 真正的数据护城河是 **outcome-labeled repair corpus**：baseline fail、patch pass、negative control、test integrity、human accept/reject、post-merge recurrence。没有这些，Copilot/CodeQL 把它做成一个 Check 就完了。
- “Actions runner = sandbox”只对一半。ephemeral 不是 trust boundary。必须拆成 **untrusted repair job**（无 secrets、只读 token、无写权限）和 **trusted verify/sign job**（新 runner、固定 SHA 的 reusable workflow、只信 patch，不信 agent 上传的 evidence）。
- 合规团队是买家，不是日常用户；日常用户是 platform engineer。

### 辩论后的共同结论

1. **不做通用 Agent。** Codex、Claude Code、mini-swe-agent、OpenHands SDK 都是执行器，GreenGate 只做适配。
2. **不自建 Sandbox。** GitHub-hosted runner 是默认执行层；本地 Docker 只保留为 dev/self-host 模式。
3. **不做通用 Dashboard。** 只保留薄 Repair Queue：待审批、证据、拒绝/重跑。GitHub Checks/PR 是主界面。
4. **不做通用 flaky 分析。** 集成 Trunk/BuildPulse；GreenGate 只处理 deterministic failure。
5. **不造 Evidence 信封。** 用 in-toto predicate + cosign；内部 EvidenceBundle 保留为 predicate 的输入模型。
6. **保留预检 Policy。** 路径、fork/secrets、预算、确定性判定必须在 Agent 执行前完成；最终审批交给 CODEOWNERS、`/approve`、Environments、Rulesets。
7. **护城河是数据，不是 schema。** 每次修复都要产出可评测的 outcome：baseline 3/3 fail、patched 3/3 pass、negative control、测试是否被弱化、人工接受/拒绝、合并后是否复发。

## GitHub 生态取舍

数据来自 GitHub API（2026-12-17），星数仅作生态位置参考。

| 层 | 复用/集成 | 不自建 |
| --- | --- | --- |
| 通用 Agent | [SWE-agent/mini-swe-agent](https://github.com/SWE-agent/mini-swe-agent)（10.6k★）、[OpenHands](https://github.com/OpenHands/OpenHands)（95.7k★）、[SWE-agent](https://github.com/SWE-agent/SWE-agent)（21k★）、Codex/Claude CLI | Agent loop、工具调用框架 |
| 代码审查注释 | [reviewdog/reviewdog](https://github.com/reviewdog/reviewdog)（9.8k★）、[danger/danger](https://github.com/danger/danger)（5.7k★） | 审查 UI、规则市场 |
| 依赖失败 | [Renovate](https://github.com/renovatebot/renovate)（23.5k★）、[Dependabot core](https://github.com/dependabot/dependabot-core)（5.9k★） | 依赖解析/升级引擎 |
| 安全失败 | [CodeQL Action](https://github.com/github/codeql-action)（1.7k★）、GitHub Copilot Autofix | 安全扫描器 |
| Flaky 检测 | Trunk Flaky Tests / [BuildPulse Action](https://github.com/buildpulse/buildpulse-action) | Flaky 大盘、历史评分 |
| 执行层 | GitHub Actions / [actions/runner](https://github.com/actions/runner)（6.5k★） | Runner 池、Docker 镜像农场 |
| 来源/签名 | [in-toto](https://github.com/in-toto/in-toto)（1.1k★）、[SLSA GitHub Generator](https://github.com/slsa-framework/slsa-github-generator)（608★）、[cosign](https://github.com/sigstore/cosign)（6.5k★） | 自定义 evidence 信封 |
| PR/Check/策略 | GitHub REST/GraphQL：Checks、Draft PR、Rulesets、Environments、CODEOWNERS、collaborator permission | PR/合并队列/权限系统 |

结论：**只自建五样**——失败→复现命令映射、test oracle、独立验证、签名 predicate、跨仓库 repair 数据集；外加一层 GitHub App 编排。

## 目标架构

```text
GitHub App（控制面）
  workflow_run.completed / check_suite.completed / issue_comment
        │
        ├─ preflight：路径策略 / fork+secrets 风险 / 预算 / deterministic 判定
        │
        ├─ 低风险：repository_dispatch 到默认分支固定 SHA 的 greengate-repair.yml
        │      └─ untrusted repair job：无 secrets、只读 token、Codex/Claude/mini-swe-agent
        │             └─ 上传 patch + baseline/patched 运行结果 artifact
        │
        ├─ 高风险：CODEOWNERS / `/approve` 人工审批后才 dispatch
        │
        └─ trusted verify job：新 runner、OIDC、固定 SHA
               ├─ 应用 patch，不信任 agent 的 evidence
               ├─ baseline 3/3 fail、patched 3/3 pass、negative control、test integrity
               ├─ 产出 in-toto predicate，cosign keyless 签名
               └─ Draft PR + Check Run + 薄 Repair Queue
```

关键安全约束：

- 禁止 `pull_request_target`；repair workflow 只能从默认分支固定 SHA dispatch。
- Fork PR 不注入 secrets。
- repair job 与 verify/sign job 分离；sign job 才拿 `id-token: write`。
- 测试被删除/弱化、patch 改测试、negative control 失败，一律不签。

## 保留 / 砍掉 / 集成 / 自建

### 保留

- `workflow_run` 入口、失败分类的确定性规则、test gate、薄审批队列、预算、路径策略。
- 当前 EvidenceBundle 作为内部模型（predicate 的输入），不直接当对外标准。

### 砍掉

- 通用 Agent runtime、自建 sandbox/runner 池、通用 Dashboard、通用 flaky 分析、policy DSL、PR/merge 栈。
- 不再扩团队/项目/聊天/看板等 workspace 功能。

### 集成

- Agent：Codex、Claude Code、mini-swe-agent、OpenHands SDK。
- GitHub：Checks、Draft PR、Rulesets、Environments、CODEOWNERS、Actions artifacts、OIDC。
- 生态：reviewdog、Trunk/BuildPulse、Renovate/Dependabot、CodeQL/Copilot Autofix、in-toto/SLSA/cosign。

### 自建

- `greengate-app`：GitHub App 控制面、preflight、queue、dataset writer。
- `greengate-actions`：固定 SHA 的 reusable `repair.yml` / `verify.yml`。
- `greengate-predicate`：in-toto schema、verifier、cosign keyless。
- `greengate-eval`：私有评测集与 benchmark。

## 6 个月路线

### 0–2 月：收窄并证明

- 只支持 pytest + GitHub Actions。
- 只做 deterministic test/build/dependency failure。
- 打通：failure→repro command→baseline fail→patch→patched pass→签名 predicate→Draft PR。
- 目标：30% 失败能自动复现，10% 产出被接受修复，5 个合规压力平台设计伙伴。

### 2–4 月：可信验证与 GitHub 原生审批

- 拆 untrusted repair / trusted verify。
- preflight：路径、fork/secrets、预算、deterministic。
- 薄 Repair Queue（审批/证据/重跑）。
- 接 reviewdog、Trunk/BuildPulse、Renovate/Dependabot。
- 加 negative control、test-integrity、post-merge recurrence。

### 4–6 月：数据集与商业化

- 加 jest、go test。
- 组织级 repair corpus + 私有 benchmark。
- 目标：2 个付费客户；指标看 verified repair acceptance、regression rate、human rework、time-to-green、cost per verified fix。
- 止损线：6 个月拿不到 5 个设计伙伴，或自动复现率 <30%，或人工接受率 <10%，就退回开源诊断器。

## ICP 与指标

- 买家：平台/安全负责人；日常用户：platform engineer。
- 组织：SOC2/ISO 27001 阶段、5–20 名平台工程师、GitHub Actions 为主、CI 失败阻塞发布。
- 不买单的人：只想要 AI code review 的团队；那是 CodeRabbit/Graphite 的地盘。
- 核心指标：verified fix acceptance、post-merge regression、human rework、time-to-green、cost per verified fix。

## 对当前代码的直接含义

- `runner.py` 保留为 **self-hosted/local adapter**；新增 `greengate-actions` reusable workflow 作为默认执行层。
- 当前 `EvidenceBundle` 保留；新增 `predicate.py` 输出 in-toto predicate，`cosign` 签名在 verify job。
- Dashboard 不再扩功能，只保留 Runs / Approvals / Evidence / Status；Usage 可留作运营数据。
- 分类器继续“确定性规则 + LLM fallback”，但投资重点转向 failure→repro→oracle 映射。
- 不继续扩 Docker sandbox 功能；本地 Docker 作为 dev fallback，生产用 GitHub-hosted runner。
- 新增 `greengate-eval`：base SHA、baseline、patch、negative control、人工结论、复发标记。

## 未决问题

1. in-toto predicate 的字段和签名信任策略，需要和 2–3 个设计伙伴共同定。
2. 跨仓库 repair corpus 的数据隐私与 opt-in 模式。
3. 测试完整性除了“禁止改测试”之外，是否引入 mutation testing/negative control 作为默认门槛。
4. GitHub-hosted runner 的 Actions 分钟成本，是否转嫁给客户或打包进订阅。

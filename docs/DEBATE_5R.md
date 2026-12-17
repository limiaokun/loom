# GreenGate 三方五轮辩论

日期：2026-12-17  
参与者：Claude、Codex、DeepSeek Harness（DSH）  
规则：平等身份、只读、不改代码、至少五轮  
输入：当前 GreenGate 代码、真实 Draft PR、GitHub 生态数据（2026-12-17）

## 结论先行

GreenGate 不是 Agent，不是 Sandbox，不是 Evidence 格式，也不是合规平台。

**它是独立于补丁作者的、以可复现反例为凭据的对抗性否决器（adversarial counterfactual verifier）：把一次失败冻结成可复现 oracle，判定任意 Agent 的补丁是否因果修好、且没有弱化测试，作为 required Check 或 pre-PR block 放行。**

首客不是“有合规压力的团队”，而是：**补丁吞吐高、假绿损失大、且有权限设卡**的平台团队。合规是需求来源，不是首客筛选器。

## 五轮过程

### Round 1 — Codex：缩成 GitHub 原生验证层

Codex 的核心主张：

> GreenGate 不该做“另一个 coding agent”，而应缩成 GitHub 原生的 CI 失败复现与验证层。

它主张砍掉：

- Agent runtime
- Sandbox / runner 池
- 通用分类器
- 独立 Dashboard
- 自定义 Evidence 格式
- Policy DSL
- PR / merge 栈

它认为楔子是“证明补丁真的复现并修好了这次失败”，复用 in-toto/SLSA/cosign、GitHub Rulesets/Environments/CODEOWNERS、reviewdog、Renovate/Dependabot。首客：10–50 人、20+ 仓库、无强合规。

### Round 2 — DSH：错的一刀是砍 Evidence

DSH 同意四刀：执行层、通用分类器、独立 Dashboard、自建 PR/策略栈。但它明确反对“砍自定义 Evidence”：

> in-toto/SLSA/cosign 只证来源，不证补丁修好了这次失败。正确性 predicate、baseline/patch/负对照、test integrity 必须自建，这是产品本体。

DSH 对楔子的判断更窄：

> 有楔子，但很窄：在“确定性复现+反事实验证”，不在“AI 修 CI”。10–50 人无合规团队没有楔子，Copilot/Jules 免费就够；有审计压力的平台团队才有。他们愿不愿把 required Check 交给 GreenGate，是唯一试金石。

DSH 给 Codex 的最难问题是信任根：

> 验证跑在客户的 GitHub-hosted runner 和 reusable workflow 上，信任根归谁？客户 maintainer 能改 workflow 和测试时，你签的“通过”证明的是补丁，还是客户愿意让你签的东西？

### Round 3 — Claude：不能砍 predicate 与反事实验证

Claude 接受 DSH 的一半：可以砍自定义 envelope，不能砍 predicate + verifier + 反事实验证。

> GreenGate 的产品本体不是 evidence JSON，而是“这个补丁在什么 base、什么命令、什么 oracle 下被验证为修好，且没有作弊”的可复核决策。evidence 是载体，不是产品。

Claude 不同意“只有审计压力团队才有楔子”：

> 合规团队是最好的 beachhead，但楔子本身是“确定性复现 + 反事实验证”，它对任何 CI 贵、PR 排队、AI 补丁不可信的团队都成立。无合规团队不是没痛点，只是不愿为“审计”付钱；他们可能为“减少红 CI 和人工返工”付钱。

Claude 还给 DSH 的冷启动问题一个答案：先卖 verifier，单仓库也能产生价值；receipt 可导出、离线验证；corpus 是 opt-in 复利，不是第 0 天前提。GitHub 持有 Check 结果没关系，签名 predicate 写进 artifact/attestation，可作为内部审计/SIEM/SLSA 链的输入。

Claude 加了一条 DSH 没强调的约束：

> 不要把“修复成功率”当唯一指标。如果 Agent 通过删除测试、放宽断言、改 snapshot 来“修好”，成功率越高越危险。test integrity 和 negative control 必须是一等公民。

### Round 4 — Codex：产品是信任裁决，我让步信任根

Codex 对产品定义做了关键收敛：

> 产品是“verifier 在冻结 base、oracle、策略下作出的可复核裁决”；evidence 只是载体。

它对“楔子”的变量重新定义：

> 楔子既不是合规，也不是“CI 贵”。真正条件是：补丁供给超过人工审查能力、假绿代价高、客户有权限把它设为 required Check。

Codex 用一个反例同时反驳 DSH 和 Claude：

> 40 人物流 SaaS，无合规团队、CI 也不算贵，但 10 个 agent 每天向支付服务提交 30 个补丁，假绿一次就是事故；它会把独立裁决设为 required。DSH 错在“无合规=无楔子”，Claude 错在“楔子=CI 贵”。

Codex 对 DSH 的信任根问题做出明确让步：

> 在客户 GitHub-hosted runner、客户可改 workflow/tests 时，信任根不在 GreenGate：客户控制执行根、测试和策略；GreenGate 只能控制 verifier 代码、oracle 快照、裁决逻辑和签名密钥。签名只能证明 verifier commit X 在策略 Y 下，对不可变快照 Z、命令 C 观察到 baseline/patch/负对照结果并给出裁决 V。它不证明测试完备、runner 未篡改或客户诚实。

Codex 对“为什么客户不直接用 Copilot + 自跑测试”的回答：

> 客户买的是独立否决权，不是签名。Copilot 自己跑测试再标绿，本质是作者自证；第三方 required Check 的价值是利益冲突下的对抗性复核——冻结 base、测试哈希、负对照、禁止删测和放宽断言，并有权拒绝任何 agent 的补丁。

### Round 5 — DSH：楔子仍在，但换坐标；pivot 到 pre-PR veto

DSH 承认信任根让步部分推翻了自己的首客判断：

> 信任根让步砍掉的不是我第二轮说的“确定性复现+反事实验证”，砍掉的是我把它挂在“有审计压力的平台团队”名下。客户自有 runner、可改 workflow/tests 时，我们卖不出 attestation，审计买家买到的是最弱交付。所以楔子仍在，但换坐标：假绿损失×补丁吞吐×愿设 required Check。审计压力降级为需求来源，不再是首客筛选器。

DSH 同意 Codex 的“独立否决权”，但要求改写：

> 把“独立”限定为“独立于补丁作者（含生成它的 agent）”，不能写成独立于客户执行环境；否决必须带 oracle 判定的可复现反例，否则只是意见。

DSH 对 corpus 的判断：

> 跨仓库 corpus 是伪护城河：它可被公开复现、被大厂一抓就有、冷启动还要烧钱。真资产是“反例库+oracle/negative control 的命中率轨迹”，且必须绑定具体客户的契约与测试完整性回归，属于副产品，不是入口。

DSH 给出 90 天没有客户愿意设 required Check 时的具体 pivot：

> 把否决点从 required Check 前移到 agent 提交口，做同步 pre-PR 否决 API/SDK，嵌入客户 agent harness，返回 block+反例；按裁决计费。买方是管 agent 舰队的平台团队，不是 CI/安全。90 天验证：3 个伙伴接入，影子跑后转阻断，指标从“配了几个 required Check”换成“每周拦下多少致命假绿、接受率多少”。至少一个把 block 写进默认策略才算数。

DSH 最终定义：

> GreenGate 是独立于补丁作者、以可复现反例为唯一凭据的对抗性否决器，只向有设卡权且承担假绿损失的高吞吐平台团队出售有边界的裁决。

## 最终共识

### 产品

**独立对抗性反事实验证器 / 否决器。** 不是 Agent、不是 Sandbox、不是 Dashboard、不是 Evidence 格式、不是合规平台。

### 楔子

三个条件同时成立：

1. Agent/补丁吞吐超过人工审查能力
2. 假绿一次就有真实业务损失
3. 客户有权限把裁决设为 required Check 或 pre-PR block

合规压力只是需求来源之一，不是首客筛选器。

### 信任边界

- 客户执行环境 = 客户信任根；GreenGate 只卖“有边界的裁决”，不卖“独立审计 attestation”。
- 签名只证明：verifier commit、策略、oracle 快照、命令、baseline/patch/负对照结果、裁决。
- 只有在 GreenGate 控制执行环境，或客户提供可验证执行证明后，才升级审计级声明。
- “独立”= 独立于补丁作者/Agent，不是独立于客户执行环境。

### 护城河

- 不是 Evidence schema。
- 不是 cross-repo corpus（伪护城河）。
- 是 per-customer 的“反例库 + oracle/negative-control 命中率轨迹 + 测试完整性回归”，作为交易副产品积累。
- 长期是“可复核裁决”的信任品牌与数据，而非格式。

### 不造

- Agent runtime / agent loop
- 自建 sandbox / runner 池
- 通用 Dashboard / workspace
- 通用 flaky 分析
- 自定义 Evidence 信封
- Policy DSL
- PR / merge queue

### 只造

1. 失败 → 复现命令 → deterministic 判定
2. 修复 oracle：baseline 3/3 fail、patched 3/3 pass、negative control、test integrity
3. 预检路径/secrets/预算（固定 schema，不是 DSL）
4. untrusted repair / trusted verify 分权与 trust root
5. 签名 predicate + verifier
6. per-customer 反例/oracle 资产
7. GitHub App 编排 + 薄 Repair Queue
8. pre-PR block API/SDK（pivot 备选）

## GitHub 生态复用

| 层 | 复用/集成 | 不自建 |
| --- | --- | --- |
| Agent 执行器 | [mini-swe-agent](https://github.com/SWE-agent/mini-swe-agent)、[OpenHands](https://github.com/OpenHands/OpenHands)、Codex/Claude CLI | Agent loop |
| 审查注释 | [reviewdog](https://github.com/reviewdog/reviewdog)、[danger](https://github.com/danger/danger) | 审查 UI |
| 依赖失败 | [Renovate](https://github.com/renovatebot/renovate)、[Dependabot](https://github.com/dependabot/dependabot-core) | 依赖引擎 |
| 安全失败 | [CodeQL Action](https://github.com/github/codeql-action)、Copilot Autofix | 安全扫描器 |
| Flaky | Trunk Flaky Tests / [BuildPulse](https://github.com/buildpulse/buildpulse-action) | Flaky 大盘 |
| 执行 | [actions/runner](https://github.com/actions/runner)、GitHub-hosted runner | Runner 池 |
| 来源/签名 | [in-toto](https://github.com/in-toto/in-toto)、[SLSA Generator](https://github.com/slsa-framework/slsa-github-generator)、[cosign](https://github.com/sigstore/cosign) | 自定义信封 |
| PR/Check/策略 | GitHub Checks、Draft PR、Rulesets、Environments、CODEOWNERS | PR/合并队列/权限系统 |

## 修订路线图

### 0–3 月：先证明有人愿意设卡

- Python/pytest，单一失败类型。
- 冻结 base，baseline 3/3 fail，patch 3/3 pass，negative control，test integrity。
- 1 个设计伙伴在 90 天内承诺把裁决设为 required Check。
- 如果没人愿意：立刻 pivot 到 pre-PR block API/SDK，3 个伙伴影子接入。

### 3–6 月：有边界的裁决

- 2–3 个 required Check。
- GitHub App + 固定 SHA 的 reusable workflow。
- untrusted repair / trusted verify 分权。
- in-toto predicate + cosign；只声明能证明的部分，不卖审计 attestation。
- 接 reviewdog、Trunk/BuildPulse、Renovate/Dependabot。

### 6–9 月：审计级能力只在控制执行后

- 只有 GreenGate 控制执行，或客户提供可验证执行证明，才升级“独立审计”声明。
- 5 个付费/设计伙伴；否则停止扩张。

### 指标

不要只看修复成功率。核心指标：

- 每周拦下的致命假绿数
- 人工接受率 / 否决接受率
- test-integrity 违规率
- 合并后复发率
- time-to-green
- cost per verified verdict

止损：90 天无人承诺设卡 → pivot；6 个月 <5 客户或接受率 <30% → 停止扩张。

## 对当前代码的含义

当前 GreenGate 是“修复流水线原型”，不是“验证器产品”。下一步不是继续加 Dashboard 或 Agent 支持，而是：

1. 把 `runner.py` 的执行逻辑拆成 `oracle.py`（baseline/patch/负对照/test integrity）与 `verifier.py`（裁决）。
2. `EvidenceBundle` 降级为 predicate 输入；新增 in-toto predicate 输出。
3. 新增 `preflight.py`：路径/secrets/预算/确定性判定，作为 Agent 前闸门。
4. 新增 `greengate-actions` reusable workflow：untrusted repair / trusted verify 分权。
5. Dashboard 停止扩张，只保留 Runs / Approvals / Evidence / Status。
6. 新增 pre-PR block API/SDK 作为 pivot 备选。
7. 不再扩 Docker sandbox；本地 Docker 仅 dev fallback，生产用 GitHub-hosted runner。

真实 PR #22 证明了“能修 + 能开 Draft PR”，但还没有证明“oracle 级反事实验证”。下一步的含金量在后者。

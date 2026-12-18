# 真实 PR 试点（POLA-9）

目标：在 PR #23 之外再跑真实 PR，验证 `greengate verify-pr` 的 allow / block / inconclusive
分布，确认它不会把“看起来绿”的 PR 放行。

## 结论

| # | PR | base SHA | verdict | baseline | patched | negative | 耗时 |
|---|----|----------|---------|----------|---------|----------|------|
| 1 | [#22](https://github.com/limiaokun/test--/pull/22) | `0ae0a5e85684` | **allow** | fail 3/3 | pass 3/3 | fail 1/1 | 1.14s |
| 2 | [#17](https://github.com/limiaokun/test--/pull/17) | `7fdaf8f723ee` | **block** | fail 3/3 | fail 1/1 | 未执行 | 0.58s |
| 3 | [#23](https://github.com/limiaokun/test--/pull/23)（复跑） | `6432b7c0dc9f` | **allow** | fail 3/3 | pass 3/3 | fail 1/1 | 0.96s |
| 4 | #22 + 对照 oracle | `0ae0a5e85684` | **inconclusive** | pass 1/1 | 未执行 | 未执行 | 0.78s |

- 两个真实 PR：#22（修复 demo CI，allow）与 #17（只改 README，block）。
- PR #23 复跑结果与 POLA-3 记录一致（allow），说明同一 PR 可在新环境复算。
- 未出现 false pass。#17 是“CI 看起来没坏事、但没有修复目标失败”的真实反例。
- 对照组把 oracle 换成在 base 上就通过的 `python -m pytest --version`，GreenGate 返回
  **inconclusive** 而不是 allow：baseline 不红就不放行。
- 试点中发现两个 **Windows 下的 false block**（安全侧误判），均已修复并加了回归测试。

## 环境

- 仓库：`limiaokun/test--`（Issue-Fix-Bot），默认分支 `main`。
- Oracle：该仓库 `greengate-demo/failing` 分支的 CI 断言，见
  `.github/workflows/ci.yml:13`：

  ```text
  python -c "from pathlib import Path; p=Path('greengate_demo.txt'); assert p.exists() and p.read_text().strip()=='fixed', 'greengate_demo.txt must contain fixed'"
  ```

  这是 O(100ms) 的纯文件断言，适合作为反事实 oracle；不涉及安装依赖。
- 运行环境：Windows 11、Python 3.13.14、`greengate @ e5994f3`（含 `9f77fbf` 的 Windows
  修复）。
- GitHub 访问：`github.com:443` 的 git 协议不可用，`verify-pr` 走 GitHub API tarball 检出
  （`checkout_archive`），与 PR #23 当时的 API-only 模式一致。
- 未使用 `--check`：本轮只产出证据，不向 PR 写 `GreenGate / verification` Check。

## 复算命令

凭证只从环境变量读取，不写入仓库：

```bash
export GREENGATE_GITHUB_TOKEN=<有 repo:read 权限的 token>
```

先把 oracle 放进变量（双引号内层用单引号，Windows 与 Git Bash 都能通过）：

```bash
ORACLE="python -c \"from pathlib import Path; p=Path('greengate_demo.txt'); assert p.exists() and p.read_text().strip()=='fixed', 'greengate_demo.txt must contain fixed'\""
```

Prime PR（allow）：

```bash
uv run greengate verify-pr --repo limiaokun/test-- --pr 22 \
  --test-command "$ORACLE" --runs 3 --negative-runs 1 --json
```

无关 PR（block）：

```bash
uv run greengate verify-pr --repo limiaokun/test-- --pr 17 \
  --test-command "$ORACLE" --runs 3 --negative-runs 1 --json
```

PR #23 复跑：把 `--pr 22` 换成 `--pr 23`。

Inconclusive 对照：把 oracle 换成在 base 上就通过的版本：

```bash
uv run greengate verify-pr --repo limiaokun/test-- --pr 22 \
  --test-command "python -m pytest --version" --runs 3 --negative-runs 1 --json
```

退出码：allow=0，block/inconclusive=2，参数或 IO 错误=1。完整 Evidence/Predicate 见
`docs/pilot/*.json`。

## 结果明细

### #22 — allow

- base `0ae0a5e85684abe884e3043b560af0f55be48dcb`，head
  `56ce4d49c456d412adc66666579b0bc385d43904`。
- patch 只新增 `greengate_demo.txt`，`test_files_changed=[]`。
- baseline 3/3 fail；patched 3/3 pass；撤销补丁后 negative 1/1 fail。
- `patch_sha256=40fd1161…b025a5`，`predicate_digest=5edc62fb…24d3d0`。
- Evidence：`docs/pilot/pr-22.json`。

### #17 — block

- base `7fdaf8f723ee08e42f9534292060a75edd8a40c3`，head
  `0b7e80460c1bbfcabadb3400318cc27695ec068c`。
- PR 只追加 README 注释，不触碰 `greengate_demo.txt`。
- 判定：baseline 3/3 fail 可复现；patch 应用成功但 patched 仍然 fail，因此
  `patched run 1/3 was failed; patch does not make the test green`。
- 这不是“代码坏”，而是“该 PR 没有修复被验证的失败”，所以不能给 allow。
- `patch_sha256=64521b89…290922`，`predicate_digest=d64a222d…daebd1`。
- Evidence：`docs/pilot/pr-17.json`。

### #23 — allow（复跑）

- base `6432b7c0dc9fc356aa8b84c6bdea1eff4fcad21a`，head
  `f040536efa2dfd2f6ec806ccb6cfb2dc97eecab8`。
- 与 POLA-3 的结论一致；本次在 Windows + API 检出的组合下重新得到 3/3 fail、3/3 pass、
  1/1 negative fail。
- Evidence：`docs/pilot/pr-23.json`。

### Inconclusive 对照

- 同一个 PR #22，但 oracle 改为 `python -m pytest --version`（在 base 上退出码 0）。
- 判定：`baseline run 1/3 was passed; failure is not deterministic`，verdict 为
  **inconclusive**，`allowed=false`。
- 结果证明：GreenGate 不会因为“测试现在是绿的”就放行；baseline 必须能复现失败。
- Evidence：`docs/pilot/inconclusive-control.json`。

## 基线可复现性与假绿

- 每个真实 PR 的 baseline 都是 3/3 同一个失败，且 #22 在两次独立运行中结果一致，没有出现
  flaky。
- 负控（撤销 patch 后重新失败）在 #22/#23 都通过，说明 patched 的绿色确实由 patch 引起。
- 对照组覆盖了“baseline 本来就绿”的假绿路径：结论是 inconclusive，不是 allow。
- 本轮没有 false pass。相反，发现的两个问题都是 false block（把好 PR 判成 block）。

## 发现的问题

### 1. Windows 文本模式改写 patch 行尾，导致 context diff 无法应用（已修复）

现象：修复前对 #17 的首次验证返回：

```text
verdict: block
reason: patch does not apply: error: patch failed: README.md:154
```

但同一 diff 在 Linux 上可应用。根因是 `verify_patch` 用
`Path.write_text()` 写临时 patch 文件；Windows 文本模式把 `\n` 写成 `\r\n`，而
`checkout_archive` 按字节解包 tarball，工作区文件是 LF，于是 context 行永远匹配不上。
新增文件（如 #22/#23）没有 context，所以不受影响。

复现：

```bash
# 1. 取带 context 的 PR diff（#17 只改 README）
curl -sL -H "Authorization: Bearer $GREENGATE_GITHUB_TOKEN" \
  -H "Accept: application/vnd.github.v3.diff" \
  https://api.github.com/repos/limiaokun/test--/pulls/17 -o pr17.diff

# 2. 模拟旧代码：用 Python 文本模式把 patch 写到临时文件（Windows 下变 CRLF）
python -c "open('pr17-crlf.diff','w').write(open('pr17.diff').read())"

# 3. 在按字节解包的 LF 仓库里
git apply --check pr17.diff        # 成功（LF patch + LF 工作区）
git apply --check pr17-crlf.diff   # 失败：patch failed
```

修复：`9f77fbf` 将 patch 文件改为 `newline=""` 写入（verifier 与 runner 两处），并让测试
夹具生成 LF 文件。修复后 #17 的 block 原因变为真正的
`patch does not make the test green`。回归测试：
`tests/test_verifier.py::test_verify_patch_applies_context_patch_on_lf_worktree`。

### 2. 同一秒内同尺寸修改触发 stale `.pyc`，导致 patched 误判失败（已修复）

现象：连续运行验证时，`patched` 偶尔仍执行旧代码。根因：baseline 运行时 pytest 生成了
`__pycache__`；若 patch 后的模块文件大小不变、mtime 秒数不变，CPython 会认为 `.pyc` 仍然
有效，直接加载 baseline 的字节码。

复现（同一目录、同一秒内）：

```bash
printf 'def answer():\n    return 1\n' > app.py
printf 'from app import answer\n\ndef test_answer():\n    assert answer() == 2\n' > test_app.py
python -m pytest -q                    # fail，并写入 __pycache__
printf 'def answer():\n    return 2\n' > app.py   # 同尺寸，同一秒
python -m pytest -q                    # 仍 fail（加载了旧 pyc）
rm -rf __pycache__
PYTHONDONTWRITEBYTECODE=1 python -m pytest -q   # 先跑 baseline
printf 'def answer():\n    return 2\n' > app.py
PYTHONDONTWRITEBYTECODE=1 python -m pytest -q   # pass
```

修复：`9f77fbf` 在 `_sanitized_env` 中强制
`PYTHONDONTWRITEBYTECODE=1`，验证命令不再产生字节码。

两个问题都属于“误杀”而非“放假”，但都会破坏 verdict 的可信度，因此在本轮一并修掉。

## 限制

- oracle 是 demo 仓库的 CI 断言，不是 `test--` 的完整 `pytest` 套件；结论只说明
  `verify-pr` 在该 oracle 下的行为，不代表对整个仓库测试的覆盖。
- #17 是已关闭的旧 PR，其 block 表示“没有修复指定失败”，不表示该 PR 本身有害。
- 未验证 fork PR、跨仓库 PR、以及 `--check` 写 Check 的链路；这些留给后续试点。
- 耗时只包含验证本身（tarball 检出约数百毫秒），不含 GitHub 下载大仓库的冷启动时间。

## 验收

```bash
uv run pytest
uv run ruff check .
```

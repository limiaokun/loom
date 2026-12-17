# Reusable GitHub Actions 模板

`deploy/workflows/greengate-verify.yml` 是一个 `workflow_call` 模板，把验证与签名拆成两个 job：

```text
verify job: 无 id-token，跑测试 + greengate verify-patch
sign job:   仅下载 verdict artifact，id-token: write，cosign sign-blob
```

## 使用

1. 把模板复制到 GreenGate 仓库的 `.github/workflows/`，或发布成 private reusable workflow。
2. 把 `your-org/greengate` 替换成实际仓库，并把 `greengate_ref` 固定到完整 SHA。
3. 调用方先把 patch 放到工作区，再调用：

```yaml
jobs:
  green:
    uses: your-org/greengate/.github/workflows/greengate-verify.yml@<full-sha>
    with:
      test_command: "uv run pytest -q"
      patch_path: "fix.patch"
      runs: "3"
      negative_runs: "1"
```

## 安全边界

- verify job 不给 `id-token: write`；测试代码无法拿 OIDC 身份。
- sign job 不 checkout/执行仓库代码，只下载 verdict 并签名。
- `greengate_ref` 必须固定完整 SHA，不要用 `main`。
- 模板通过 `env:` 传递 `test_command / patch_path / greengate_ref`，不要改回 `${{ inputs.* }}` 直接插进
  `run:`，否则调用方 workflow 可注入 sign job。
- 即使这样，verify job 跑的是客户测试，测试理论上仍可篡改 verdict 文件；签名只证明
  “sign job 看到的 verdict”，不证明测试诚实。要升级为独立审计，必须让 GreenGate 控制执行环境，
  或客户提供可验证执行证明。详见 `docs/SIGNING.md`。
- 建议 GreenGate App 用 `checks: write` 写 `GreenGate / verification`，不要用仓库 `GITHUB_TOKEN`。

## 当前限制

- 模板中的安装地址是占位符，GreenGate 还没有发布到 PyPI。
- 模板未在本仓库 CI 中执行；它是分发模板，不是 Production workflow。

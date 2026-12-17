# Predicate 签名边界

GreenGate 生成 in-toto Statement v1 + verification predicate。签名不是验证器的一部分，
必须由 trusted job 完成。

## 两种模式

### 1. GitHub OIDC keyless（推荐）

在 **trusted sign job** 中：

```yaml
permissions:
  contents: read
  id-token: write   # 只给 sign job
steps:
  - uses: sigstore/cosign-installer@v3
  - run: |
      greengate sign-predicate \
        --statement verdict.json \
        --bundle verdict.sigstore.json
```

`cosign sign-blob` 会把 GitHub OIDC 身份写进 Sigstore bundle。

### 2. 自托管 key

```bash
greengate sign-predicate \
  --statement verdict.json \
  --bundle verdict.sigstore.json \
  --key /run/secrets/cosign.key
```

## 绝不能做的事

- **不要在 agent/repair job 里给 `id-token: write`**。Agent 运行的仓库代码可以读取 OIDC
  环境变量，等于把签名身份交给不可信代码。
- **不要在同一 job 里边跑不可信测试边签名**。测试可以篡改 `verdict.json`；签名只能证明
  “sign job 看到的文件”，不证明测试诚实。
- 不要把签名当作“独立审计”，除非执行环境由 GreenGate 控制，或客户提供可验证执行证明。

## 验证

```bash
cosign verify-blob verdict.json \
  --bundle verdict.sigstore.json \
  --certificate-identity <expected-identity> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com

# 或使用 GreenGate 包装：
greengate verify-predicate --statement verdict.json --bundle verdict.sigstore.json \
  --identity <expected-identity> --issuer https://token.actions.githubusercontent.com
```

`greengate verify-patch --predicate-out verdict.json` 只生成 predicate，不签名。

## 当前能力边界

- `greengate sign-predicate` 已实现，调用 `cosign sign-blob`。
- 签名信任根取决于谁控制 verify/sign job；客户可改 workflow/tests 时，这是“有边界的裁决”，
  不是独立审计 attestation。

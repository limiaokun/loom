from __future__ import annotations

from greengate.policy import evaluate_paths


def test_forbidden_paths_deny():
    result = evaluate_paths([".github/workflows/ci.yml", "src/app.py"])
    assert result.verdict == "deny"
    assert result.allowed is False
    assert ".github/workflows/ci.yml" in result.matched_paths


def test_env_and_secrets_deny():
    assert evaluate_paths([".env"]).verdict == "deny"
    assert evaluate_paths([".env.local"]).verdict == "deny"
    assert evaluate_paths(["secrets/key.pem"]).verdict == "deny"


def test_high_risk_paths_review():
    result = evaluate_paths(["Dockerfile", "src/app.py"])
    assert result.verdict == "review"
    assert result.allowed is True


def test_normal_paths_allow():
    result = evaluate_paths(["src/app.py", "tests/test_app.py", "README.md"])
    assert result.verdict == "allow"
    assert result.reasons == []


def test_custom_repo_paths():
    denied = evaluate_paths([".greengate/secret.txt"], forbidden_paths=[".greengate/**"])
    assert denied.verdict == "deny"
    review = evaluate_paths(["deploy/prod.yaml"], review_paths=["deploy/**"])
    assert review.verdict == "review"
    allowed = evaluate_paths(["src/app.py"], forbidden_paths=[".greengate/**"])
    assert allowed.verdict == "allow"


def test_nested_env_and_secrets_are_denied():
    assert evaluate_paths(["config/.env"]).verdict == "deny"
    assert evaluate_paths(["apps/web/.env.local"]).verdict == "deny"
    assert evaluate_paths(["apps/web/secrets/key.pem"]).verdict == "deny"

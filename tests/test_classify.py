from __future__ import annotations

import pytest

from greengate.classify import classify_failure, failure_signature
from greengate.models import FailureClass


@pytest.mark.parametrize(
    ("logs", "expected", "auto_fixable", "rerun_first"),
    [
        ("FAILED tests/test_api.py::test_login - AssertionError", FailureClass.TEST, True, False),
        ("SyntaxError: invalid syntax in app.py", FailureClass.BUILD, True, False),
        ("ruff check failed: E501", FailureClass.LINT, True, False),
        ("npm ERR! 404 package not found", FailureClass.DEPENDENCY, True, False),
        ("fatal: could not read Username for https://github.com", FailureClass.AUTH, False, False),
        ("403 Forbidden: resource not accessible by integration", FailureClass.AUTH, False, False),
        ("No space left on device", FailureClass.INFRA, False, True),
        ("connection reset by peer", FailureClass.FLAKY, False, True),
        ("totally unexpected output", FailureClass.UNKNOWN, False, False),
    ],
)
def test_classify_known_failures(logs, expected, auto_fixable, rerun_first):
    result = classify_failure(logs)
    assert result.failure_class == expected
    assert result.auto_fixable is auto_fixable
    assert result.rerun_first is rerun_first
    assert result.reasons


def test_timed_out_is_flaky_and_rerun_first():
    result = classify_failure("", conclusion="timed_out")
    assert result.failure_class == FailureClass.FLAKY
    assert result.rerun_first is True
    assert result.auto_fixable is False


def test_failure_signature_ignores_timestamps_and_hex():
    first = failure_signature("2026-12-16T10:00:00Z failed at abcdef1234\nboom")
    second = failure_signature("2026-12-16T11:00:00Z failed at ffffff9999\nboom")
    assert first == second


def test_checkout_cleanup_noise_does_not_win_over_test_failure():
    log = """\
Post job cleanup.
[command]/usr/bin/git config --local --unset-all http.https://github.com/.extraheader
/usr/bin/git submodule foreach --recursive git config
Traceback (most recent call last):
  File "<string>", line 1, in <module>
  File "/usr/lib/python3.14/pathlib/__init__.py", line 788, in read_text
FileNotFoundError: [Errno 2] No such file or directory: 'greengate_demo.txt'
##[error]Process completed with exit code 1.
"""
    assessment = classify_failure(log)
    assert assessment.failure_class == FailureClass.TEST
    assert assessment.auto_fixable is True


def test_specific_auth_failure_still_wins():
    assessment = classify_failure("remote: Invalid username or password. bad credentials")
    assert assessment.failure_class == FailureClass.AUTH

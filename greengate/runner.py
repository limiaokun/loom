"""End-to-end CI repair orchestration."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from greengate.agent import AgentConfig, AgentOutcome, run_agent
from greengate.classify import classify_failure
from greengate.evidence import build_evidence, redact
from greengate.github import GitHubClient, client_for_repository
from greengate.models import FailureAssessment, WorkflowFailure
from greengate.store import RunRecord, RunStore

_FAILED_JOB_CONCLUSIONS = {"failure", "timed_out"}


@dataclass(frozen=True)
class RunSettings:
    agent_backend: str = "codex"
    agent_model: str = ""
    agent_command: str = ""
    test_command: str = ""
    dry_run: bool = False
    clear_proxy: bool = True
    env_allowlist: tuple[str, ...] = ()
    timeout_seconds: int = 1800


def _failure_from_record(record: RunRecord) -> WorkflowFailure:
    return WorkflowFailure(
        repository=record.repository,
        workflow_name=record.workflow_name,
        workflow_run_id=record.workflow_run_id,
        run_url=record.run_url,
        branch=record.branch,
        sha=record.sha,
        conclusion=record.conclusion,
        event=None,
        actor=None,
        received_at=record.created_at,
    )


def _git(args: list[str], cwd: Path, *, env: dict[str, str] | None = None) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(redact(completed.stderr.strip() or completed.stdout.strip()))
    return completed.stdout.strip()


def _run_test(command: str, cwd: Path, env: dict[str, str]) -> tuple[str, str, int]:
    if not command.strip():
        return "not_configured", "", -1
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            shell=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=1800,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout or ""
        output = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        return "timeout", redact(output)[-20_000:], -1
    output = redact(completed.stdout or "")[-20_000:]
    return ("passed" if completed.returncode == 0 else "failed"), output, int(completed.returncode)


class Runner:
    def __init__(
        self,
        store: RunStore,
        settings: RunSettings,
        *,
        github_factory: Callable[[str], GitHubClient] = client_for_repository,
        agent_runner: Callable[..., AgentOutcome] = run_agent,
    ) -> None:
        self.store = store
        self.settings = settings
        self.github_factory = github_factory
        self.agent_runner = agent_runner

    def process(self, run_id: str) -> RunRecord | None:
        record = self.store.get_run(run_id)
        if record is None:
            return None
        try:
            return self._process(record)
        except Exception as exc:  # noqa: BLE001
            evidence = self._evidence(record, None, error=f"{type(exc).__name__}: {exc}")
            return self.store.update_assessment(
                record.id,
                FailureAssessment(
                    failure_class=record.failure_class,  # type: ignore[arg-type]
                    confidence=0.0,
                    reasons=[f"runner error: {type(exc).__name__}"],
                    auto_fixable=False,
                    rerun_first=False,
                    summary="Runner failed before producing a patch.",
                ),
                evidence=evidence.to_dict(),
                status="failed",
            )

    def _process(self, record: RunRecord) -> RunRecord:
        client = self.github_factory(record.repository)
        jobs = client.get_workflow_jobs(record.workflow_run_id)
        failed_jobs = [
            job
            for job in jobs
            if str(job.get("conclusion") or "").lower() in _FAILED_JOB_CONCLUSIONS
        ]
        logs_parts: list[str] = []
        for job in failed_jobs[:5]:
            try:
                logs_parts.append(client.download_job_logs(job))
            except Exception as exc:  # noqa: BLE001
                logs_parts.append(f"[log fetch failed for job {job.get('id')}: {exc}]")
        logs = "\n\n".join(logs_parts)[:120_000]
        assessment = classify_failure(
            logs,
            conclusion=record.conclusion,
            job_name=", ".join(str(job.get("name") or "") for job in failed_jobs),
        )
        base_evidence = self._evidence(record, assessment, logs=logs)
        if not assessment.auto_fixable:
            status = "rerun_recommended" if assessment.rerun_first else "needs_attention"
            return (
                self.store.update_assessment(
                    record.id, assessment, evidence=base_evidence.to_dict(), status=status
                )
                or record
            )

        if not self.settings.test_command.strip():
            return (
                self.store.update_assessment(
                    record.id,
                    assessment,
                    evidence=replace(
                        base_evidence,
                        metadata={"error": "GREENGATE_TEST_COMMAND is not configured"},
                    ).to_dict(),
                    status="needs_configuration",
                )
                or record
            )

        workdir = Path(tempfile.mkdtemp(prefix="greengate-run-"))
        try:
            repo_dir = workdir / "repo"
            branch = record.branch
            clone_args = ["clone", "--depth", "1"]
            if branch:
                clone_args.extend(["--branch", branch])
            clone_args.extend([client.clone_url, str(repo_dir)])
            env_git = dict(os.environ)
            env_git["GIT_TERMINAL_PROMPT"] = "0"
            try:
                _git(clone_args, workdir, env=env_git)
            except RuntimeError as exc:
                raise RuntimeError(f"git clone failed: {exc}") from exc
            prompt = self._prompt(record, logs, assessment)
            agent_config = AgentConfig(
                backend=self.settings.agent_backend,
                model=self.settings.agent_model,
                command=self.settings.agent_command,
                timeout_seconds=self.settings.timeout_seconds,
                env_allowlist=self.settings.env_allowlist,
                clear_proxy=self.settings.clear_proxy,
            )
            outcome = self.agent_runner(agent_config, repo_dir=repo_dir, prompt=prompt)
            if outcome.error or not outcome.patch:
                evidence = self._evidence(
                    record,
                    assessment,
                    logs=logs,
                    outcome=outcome,
                    test_status="not_run",
                    error=outcome.error or "agent produced no patch",
                )
                return (
                    self.store.update_assessment(
                        record.id, assessment, evidence=evidence.to_dict(), status="failed"
                    )
                    or record
                )

            test_env = dict(os.environ)
            test_status, test_output, _ = _run_test(self.settings.test_command, repo_dir, test_env)
            evidence = self._evidence(
                record,
                assessment,
                logs=logs,
                outcome=outcome,
                test_status=test_status,
                test_output=test_output,
            )
            if test_status != "passed":
                return (
                    self.store.update_assessment(
                        record.id, assessment, evidence=evidence.to_dict(), status="tests_failed"
                    )
                    or record
                )

            if self.settings.dry_run:
                return (
                    self.store.update_assessment(
                        record.id,
                        assessment,
                        evidence=evidence.to_dict(),
                        status="verified",
                    )
                    or record
                )

            head_branch = f"greengate/ci-{record.workflow_run_id}"
            _git(["checkout", "-B", head_branch], repo_dir, env=env_git)
            _git(["add", "-A"], repo_dir, env=env_git)
            _git(
                [
                    "-c",
                    "user.name=GreenGate",
                    "-c",
                    "user.email=greengate@users.noreply.github.com",
                    "commit",
                    "-am",
                    f"GreenGate: repair CI failure {record.workflow_run_id}",
                ],
                repo_dir,
                env=env_git,
            )
            _git(["push", "origin", head_branch], repo_dir, env=env_git)
            base = record.branch or str(client.get_repo().get("default_branch") or "main")
            pr = client.create_draft_pull_request(
                head=head_branch,
                base=base,
                title=f"GreenGate: repair CI failure #{record.workflow_run_id}",
                body=self._pr_body(evidence, assessment),
            )
            pr_url = str(pr.get("html_url") or "")
            client.create_check_run(
                head_sha=record.sha or "",
                name="GreenGate / CI repair",
                conclusion="neutral",
                title="Patch ready for human review",
                summary=(
                    f"Failure class: {assessment.failure_class.value}. "
                    f"Tests: {test_status}. Draft PR: {pr_url or 'created'}"
                ),
                details_url=pr_url or None,
            )
            final_evidence = replace(evidence, draft_pr_url=pr_url or None)
            return (
                self.store.update_assessment(
                    record.id,
                    assessment,
                    evidence=final_evidence.to_dict(),
                    status="pr_opened",
                )
                or record
            )
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _prompt(self, record: RunRecord, logs: str, assessment: FailureAssessment) -> str:
        return (
            "You are repairing a failed GitHub Actions workflow in this repository.\n"
            f"Repository: {record.repository}\n"
            f"Workflow: {record.workflow_name}\n"
            f"Run: {record.run_url or record.workflow_run_id}\n"
            f"Branch: {record.branch or 'default'}\n"
            f"Failure class: {assessment.failure_class.value}\n\n"
            "Use the logs below to reproduce the failure, make the smallest safe change, "
            "and run the configured tests. Do not create a git commit or push.\n\n"
            "<ci-logs>\n"
            f"{logs[-60_000:]}\n"
            "</ci-logs>\n"
        )

    def _evidence(
        self,
        record: RunRecord,
        assessment: FailureAssessment | None,
        *,
        logs: str = "",
        outcome: AgentOutcome | None = None,
        test_status: str = "not_run",
        test_output: str = "",
        error: str | None = None,
    ):
        effective = assessment or FailureAssessment(
            failure_class=record.failure_class,  # type: ignore[arg-type]
            confidence=0.0,
            reasons=[],
            auto_fixable=False,
            rerun_first=False,
            summary="",
        )
        evidence = build_evidence(
            _failure_from_record(record),
            effective,
            log_text=logs,
            agent_backend=outcome.backend if outcome else self.settings.agent_backend,
            agent_model=outcome.model if outcome else self.settings.agent_model,
            prompt="",
            attempt_id="",
            sandbox_mode="local",
            patch=(outcome.patch.encode() if outcome else b""),
            changed_files=outcome.changed_files if outcome else [],
            test_command=self.settings.test_command or None,
            test_status=test_status,
            test_output=test_output,
            metadata={"error": error} if error else {},
        )
        return replace(evidence, run_id=record.id)

    def _pr_body(self, evidence: Any, assessment: FailureAssessment) -> str:
        return (
            "## GreenGate CI repair\n\n"
            f"- Failure class: `{assessment.failure_class.value}`\n"
            f"- Confidence: `{assessment.confidence:.2f}`\n"
            f"- Tests: `{evidence.test_status}`\n"
            f"- Agent: `{evidence.agent_backend}` / `{evidence.agent_model}`\n"
            f"- Sandbox: `{evidence.sandbox_mode}`\n"
            f"- Patch sha256: `{evidence.patch_sha256}`\n"
            f"- Evidence digest: `{evidence.digest()}`\n\n"
            "This PR is a Draft. GreenGate never merges automatically; a human must review.\n"
        )

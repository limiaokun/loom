#!/usr/bin/env python3
"""Build the sandbox image and smoke-test it inside a container.

Run locally or in CI:

    uv run python scripts/sandbox_smoke.py

The container is started with the same hardening flags GreenGate uses at
runtime (no network, no capabilities, read-only root, tmpfs /tmp, repo bind
mount at /workspace) so a passing smoke test says something about the image
that actually runs agents. No credentials are passed in.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_DOCKERFILE = _REPO_ROOT / "deploy" / "sandbox.Dockerfile"
_DEFAULT_IMAGE = "greengate-sandbox:latest"

# Printed as key=value lines by the container. Keep the checks ordered so the
# log reads like a checklist.
CONTAINER_SCRIPT = """\
set -eu
if [ "$(id -u)" = "0" ]; then
  echo "error=container runs as root"
  exit 1
fi
echo "user=$(id -un)"
echo "uid=$(id -u)"
echo "cwd=$(pwd)"
echo "python=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
echo "pip=$(pip3 --version | cut -d' ' -f1-2)"
echo "git=$(git --version)"
echo "codex=$(codex --version 2>/dev/null)"
printf 'greengate-smoke' > .greengate-smoke
if [ "$(cat .greengate-smoke)" != "greengate-smoke" ]; then
  echo "error=workspace is not writable"
  exit 1
fi
rm -f .greengate-smoke
echo "workspace_writable=yes"
"""


def build_image(dockerfile: Path, image: str, context: Path) -> None:
    subprocess.run(
        ["docker", "build", "-f", str(dockerfile), "-t", image, str(context)],
        check=True,
    )


def docker_run_args(image: str, workspace: Path) -> list[str]:
    """The hardened runtime invocation, minus the agent command.

    Mirrors ``greengate.sandbox.build_docker_command``. The image declares its
    own unprivileged user, so no ``--user`` is needed here.
    """
    return [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        "256",
        "--memory",
        "2048m",
        "--cpus",
        "2",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=256m",
        "-v",
        f"{workspace}:/workspace",
        "-w",
        "/workspace",
        image,
        "sh",
        "-c",
        CONTAINER_SCRIPT,
    ]


def parse_checks(output: str) -> dict[str, str]:
    checks: dict[str, str] = {}
    for line in output.splitlines():
        if "=" not in line or line.startswith((" ", "\t")):
            continue
        key, _, value = line.partition("=")
        if re.fullmatch(r"[a-z_]+", key):
            checks[key] = value.strip()
    return checks


def validate(checks: dict[str, str]) -> list[str]:
    """Return a list of human-readable problems; empty means everything passed."""
    problems: list[str] = []
    if checks.get("uid") in (None, "", "0"):
        problems.append("container must not run as uid 0")
    if checks.get("user") in (None, "", "root"):
        problems.append("container must not run as root")
    if checks.get("cwd") != "/workspace":
        problems.append(f"working directory must be /workspace, got {checks.get('cwd')!r}")
    if not re.fullmatch(r"3\.\d+", checks.get("python") or ""):
        problems.append(f"python3 unavailable or unexpected version: {checks.get('python')!r}")
    if not (checks.get("pip") or "").startswith("pip "):
        problems.append(f"pip3 unavailable: {checks.get('pip')!r}")
    if not (checks.get("git") or "").startswith("git version "):
        problems.append(f"git unavailable: {checks.get('git')!r}")
    if not (checks.get("codex") or "").startswith("codex-cli "):
        problems.append(f"codex CLI unavailable: {checks.get('codex')!r}")
    if checks.get("workspace_writable") != "yes":
        problems.append("the /workspace mount is not writable by the sandbox user")
    return problems


def _image_id(image: str) -> str:
    completed = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", image],
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip() or "<unknown>"


def _workspace_for_container(root: Path) -> Path:
    """A bind-mount target the unprivileged container user can actually write.

    The image user is uid 1000; on a Linux host the temp directory has to be
    world-writable or the bind mount is read-only for that uid.
    """
    root.chmod(0o777)
    return root


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default=_DEFAULT_IMAGE, help="image tag to build and test")
    parser.add_argument("--dockerfile", type=Path, default=_DEFAULT_DOCKERFILE)
    parser.add_argument(
        "--skip-build",
        action="store_true",
        help="smoke-test an image that already exists locally",
    )
    args = parser.parse_args(argv)

    if not shutil.which("docker"):
        print("ERROR: docker is not on PATH", file=sys.stderr)
        return 2
    probe = subprocess.run(["docker", "info"], capture_output=True, text=True, check=False)
    if probe.returncode != 0:
        print("ERROR: the docker daemon is not available", file=sys.stderr)
        print(probe.stderr.strip(), file=sys.stderr)
        return 2

    if not args.skip_build:
        print(f"==> building {args.image} from {args.dockerfile}", flush=True)
        try:
            build_image(args.dockerfile, args.image, _REPO_ROOT)
        except subprocess.CalledProcessError as exc:
            print(f"ERROR: docker build failed (exit {exc.returncode})", file=sys.stderr)
            return 1

    print(f"==> image id: {_image_id(args.image)}", flush=True)
    with tempfile.TemporaryDirectory(prefix="greengate-smoke-") as tmp:
        workspace = _workspace_for_container(Path(tmp))
        argv_run = docker_run_args(args.image, workspace)
        print("==> docker run", " ".join(argv_run[:16]), "...", flush=True)
        completed = subprocess.run(argv_run, capture_output=True, text=True, check=False)

    output = (completed.stdout or "") + (completed.stderr or "")
    print(output.replace("\r\n", "\n"), end="")
    checks = parse_checks(completed.stdout or "")
    if completed.returncode != 0:
        # The in-container script aborted early; report its own reason rather
        # than a cascade of "unavailable" checks that never got to run.
        problems = [f"container exited with status {completed.returncode}"]
        if checks.get("error"):
            problems.insert(0, checks["error"])
    else:
        problems = validate(checks)
    if problems:
        print("\nFAIL: sandbox smoke test:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print("\nOK: sandbox image runs Python, git and the codex CLI as a non-root user.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

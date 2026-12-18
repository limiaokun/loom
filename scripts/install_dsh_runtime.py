#!/usr/bin/env python3
"""Install the patched Multica DSH runtime into a DeepSeek Harness profile.

The upstream bundle sets mcpConfig.failOnStartupError to true, so a transient
401 from an optional MCP server (for example multica_apps when the task is no
longer active) kills the entire DSH run. This installer downloads the bundle,
flips that flag to false, builds it, installs it into a DSH profile and runs
the profile probe.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

BUNDLE_ARCHIVE = "https://codeload.github.com/multica-ai/dsh-multica-runtime/tar.gz/refs/heads/main"
PATCH_OLD = "failOnStartupError: true,"
PATCH_NEW = "failOnStartupError: false,"
HEADLESS_BUNDLE = "@deepseek-ai/dsh-headless"


class InstallError(RuntimeError):
    pass


def patch_bundle_source(bundle_dir: Path) -> bool:
    source = bundle_dir / "src" / "index.ts"
    text = source.read_text(encoding="utf-8")
    if PATCH_NEW in text:
        return False
    if PATCH_OLD not in text:
        raise InstallError(f"{source} does not contain {PATCH_OLD!r}")
    source.write_text(text.replace(PATCH_OLD, PATCH_NEW, 1), encoding="utf-8")
    return True


def remove_headless_bundle(profile_package: Path) -> list[str]:
    if not profile_package.is_file():
        raise InstallError(f"profile package.json not found: {profile_package}")
    document = json.loads(profile_package.read_text(encoding="utf-8"))
    profile = document.get("dsh", {}).get("profile", {})
    bundles = profile.get("bundles", [])
    if not isinstance(bundles, list):
        raise InstallError("dsh.profile.bundles must be an array")
    kept = [bundle for bundle in bundles if bundle != HEADLESS_BUNDLE]
    if kept != bundles:
        profile["bundles"] = kept
        profile_package.write_text(
            json.dumps(document, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return kept


def _run(command: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    print("+", " ".join(command), flush=True)
    result = subprocess.run(command, cwd=cwd, env=env, check=False)
    if result.returncode != 0:
        raise InstallError(f"command failed ({result.returncode}): {' '.join(command)}")


def _pnpm_command() -> list[str]:
    if shutil.which("pnpm"):
        return ["pnpm"]
    if shutil.which("npx"):
        return ["npx", "--yes", "pnpm@10"]
    raise InstallError("pnpm or npx is required to build the bundle")


def _download_bundle(destination: Path) -> None:
    print(f"+ download {BUNDLE_ARCHIVE}", flush=True)
    with urllib.request.urlopen(BUNDLE_ARCHIVE, timeout=120) as response:
        payload = response.read()
    archive = destination / "bundle.tar.gz"
    archive.write_bytes(payload)
    with tarfile.open(archive) as tar:
        root = destination / "extracted"
        root.mkdir()
        tar.extractall(root)
        children = [child for child in root.iterdir() if child.is_dir()]
        if len(children) != 1:
            raise InstallError("unexpected bundle archive layout")
        for child in children[0].iterdir():
            child.rename(destination / child.name)


def install(args: argparse.Namespace) -> int:
    bundle_dir = (
        Path(args.bundle_dir).expanduser().resolve()
        if args.bundle_dir
        else Path(tempfile.mkdtemp(prefix="dsh-runtime-"))
    )
    if args.bundle_dir is None:
        _download_bundle(bundle_dir)
    if not (bundle_dir / "src" / "index.ts").is_file():
        raise InstallError(f"not a bundle checkout: {bundle_dir}")

    changed = patch_bundle_source(bundle_dir)
    print("patch:", "applied" if changed else "already applied", flush=True)

    if not args.skip_build:
        pnpm = _pnpm_command()
        _run([*pnpm, "install", "--ignore-scripts"], cwd=bundle_dir)
        _run([*pnpm, "build"], cwd=bundle_dir)

    if args.skip_install:
        print("bundle:", bundle_dir, flush=True)
        return 0

    dsh = Path(args.dsh).expanduser()
    if not dsh.is_file():
        raise InstallError(f"dsh executable not found: {dsh}")
    dsh_home = Path(args.dsh_home).expanduser().resolve()
    env = os.environ.copy()
    env["DSH_HOME"] = str(dsh_home)

    _run([str(dsh), "plugin", "--profile", args.profile, "add", str(bundle_dir)], env=env)

    profile_package = dsh_home / "profiles" / args.profile / "package.json"
    bundles = remove_headless_bundle(profile_package)
    print("profile bundles:", ", ".join(bundles), flush=True)

    _run([str(dsh), "--profile", args.profile, "--probe"], env=env)
    print("installed and probed:", bundle_dir, flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle-dir", help="existing dsh-multica-runtime checkout")
    parser.add_argument("--dsh", required=True, help="path to the dsh executable")
    parser.add_argument("--dsh-home", required=True, help="DSH_HOME directory")
    parser.add_argument("--profile", default="multica")
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--skip-install", action="store_true")
    args = parser.parse_args(argv)
    try:
        return install(args)
    except (InstallError, OSError, tarfile.TarError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

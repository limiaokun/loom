from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "install_dsh_runtime.py"
SPEC = importlib.util.spec_from_file_location("install_dsh_runtime", SCRIPT)
assert SPEC and SPEC.loader
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


def _bundle(tmp_path: Path) -> Path:
    source = tmp_path / "bundle" / "src" / "index.ts"
    source.parent.mkdir(parents=True)
    source.write_text(
        "const common = {\n    expandTemplates: false,\n    failOnStartupError: true,\n}\n",
        encoding="utf-8",
    )
    return source.parents[1]


def test_patch_bundle_source_is_idempotent(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    assert installer.patch_bundle_source(bundle) is True
    text = (bundle / "src" / "index.ts").read_text(encoding="utf-8")
    assert "failOnStartupError: false," in text
    assert installer.patch_bundle_source(bundle) is False


def test_patch_bundle_source_rejects_unknown_shape(tmp_path: Path) -> None:
    source = tmp_path / "bundle" / "src" / "index.ts"
    source.parent.mkdir(parents=True)
    source.write_text("failOnStartupError: maybe,\n", encoding="utf-8")
    with pytest.raises(installer.InstallError):
        installer.patch_bundle_source(source.parents[1])


def test_remove_headless_bundle(tmp_path: Path) -> None:
    package = tmp_path / "profiles" / "multica" / "package.json"
    package.parent.mkdir(parents=True)
    package.write_text(
        json.dumps(
            {
                "dsh": {
                    "profile": {
                        "bundles": [
                            "@deepseek-ai/dsh-base",
                            "@deepseek-ai/dsh-headless",
                            "@multica-ai/dsh-runtime",
                        ]
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    kept = installer.remove_headless_bundle(package)
    assert kept == ["@deepseek-ai/dsh-base", "@multica-ai/dsh-runtime"]
    document = json.loads(package.read_text(encoding="utf-8"))
    assert document["dsh"]["profile"]["bundles"] == kept
    assert installer.remove_headless_bundle(package) == kept


def test_remove_headless_bundle_requires_profile(tmp_path: Path) -> None:
    with pytest.raises(installer.InstallError):
        installer.remove_headless_bundle(tmp_path / "missing.json")

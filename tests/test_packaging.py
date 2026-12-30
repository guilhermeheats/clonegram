import os
import subprocess
import sys
from pathlib import Path

from clonegram import __version__, alert, backup, install, logs, systemd_units

ROOT = Path(__file__).resolve().parents[1]

try:
    import tomllib
except ImportError:  # pragma: no cover - Python 3.10
    try:
        import tomli as tomllib
    except ImportError:  # pragma: no cover
        tomllib = None


def test_pyproject_metadata_and_entrypoint():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for snippet in (
        'name = "clonegram"',
        'requires-python = ">=3.10"',
        "dependencies = []",
        'readme = "README.md"',
        'license = "MIT"',
        'license-files = ["LICENSE"]',
        'clonegram = "clonegram.__main__:main"',
        'dynamic = ["version"]',
        'version = { attr = "clonegram.__version__" }',
        '"templates/*.service"',
        '"templates/*.timer"',
    ):
        assert snippet in text, snippet
    if tomllib is not None:
        data = tomllib.loads(text)
        project = data["project"]
        assert project["name"] == "clonegram"
        assert project["requires-python"] == ">=3.10"
        assert project.get("dependencies", []) == []
        assert project["readme"] == "README.md"
        assert project["license"] == "MIT"
        assert project["license-files"] == ["LICENSE"]
        assert project["scripts"]["clonegram"] == "clonegram.__main__:main"
        assert project["dynamic"] == ["version"]
        assert "version" not in project
        tool = data["tool"]["setuptools"]
        assert tool["dynamic"]["version"] == {"attr": "clonegram.__version__"}
        assert "templates/*.service" in tool["package-data"]["clonegram"]
        assert "templates/*.timer" in tool["package-data"]["clonegram"]
    assert isinstance(__version__, str) and __version__.count(".") == 2
    assert (ROOT / "LICENSE").is_file()


def test_manifest_includes_distribution_files():
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    for entry in (
        "include LICENSE",
        "include README.md",
        "include CHANGELOG.md",
        "include docs/clonegram.1",
        "recursive-include clonegram/templates *.service *.timer",
    ):
        assert entry in manifest


def test_console_script_target_runs_version(tmp_path):
    env = os.environ.copy()
    env["HOME"] = str(tmp_path)
    env["CLONEGRAM_ENV_FILE"] = str(tmp_path / "missing-env")
    env["PYTHONPATH"] = str(ROOT)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from clonegram.__main__ import main; "
            "raise SystemExit(main(['--version']))",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"clonegram {__version__}"


def test_entrypoint_loads_env_file_before_cli_imports(tmp_path):
    env_dir = tmp_path / ".config" / "clonegram"
    env_dir.mkdir(parents=True)
    (env_dir / "env").write_text(
        "CLONEGRAM_DIR=/tmp/clonegram-packaging-data\n"
        "CLONEGRAM_UNIT=custom-package.service\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    for name in (
        "CLONEGRAM_DIR",
        "CLONEGRAM_UNIT",
        "CLONEGRAM_ENV_FILE",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        "XDG_CACHE_HOME",
        "XDG_RUNTIME_DIR",
    ):
        env.pop(name, None)
    env["HOME"] = str(tmp_path)
    env["PYTHONPATH"] = str(ROOT)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import clonegram.__main__; "
            "from clonegram import paths, service; "
            "print(paths.BASE); print(service.UNIT)",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "/tmp/clonegram-packaging-data",
        "custom-package.service",
    ]


def test_security_packaging_invariants():
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for pattern in (".env", "bot.token", "*.pem", "*.key", ".opencode", ".github"):
        assert pattern in dockerignore
    for name in (
        "clonegram.service",
        "clonegram-alert.service",
        "clonegram-backup.service",
        "clonegram-prune.service",
    ):
        text = systemd_units.read_template(systemd_units.template(name))
        assert "EnvironmentFile" not in text
        assert "Environment=CLONEGRAM_UNIT_ENV=1" in text
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(
        encoding="utf-8"
    )
    assert "${{ inputs.tag || github.ref_name }}" not in release
    assert "concurrency:\n  group: release\n  cancel-in-progress: false" in release
    assert release.count("INPUT_TAG: ${{ inputs.tag }}") == 1
    assert "  test:\n    needs: prepare" in release
    assert "  build:\n    needs: [prepare, test]" in release
    assert "  image:\n    needs: [prepare, test, build]" in release
    assert "  release:\n    needs: [prepare, build, image]" in release
    assert (
        "  pypi:\n"
        "    if: vars.PYPI_PUBLISH == 'true'\n"
        "    needs: [prepare, build, release]"
    ) in release
    assert release.count("ref: refs/tags/${{ needs.prepare.outputs.tag }}") == 4
    assert release.count("persist-credentials: false") == 4
    assert "sha256sum -- *.whl *.tar.gz > SHA256SUMS" in release
    assert "version mismatch:" in release
    assert release.count("actions/upload-artifact@v4") == 2
    assert release.count("actions/download-artifact@v4") == 3
    assert "name: checksums" in release
    assert (
        "files: |\n"
        "            dist/*.whl\n"
        "            dist/*.tar.gz\n"
        "            dist/SHA256SUMS"
    ) in release
    assert "overwrite_files: false" in release
    assert "overwrite_files: true" not in release
    assert "pypa/gh-action-pypi-publish@release/v1" in release
    assert "packages-dir: dist/" in release
    assert "permissions:\n  contents: read" in release
    pypi = release.split("  pypi:\n", 1)[1]
    assert "environment:\n      name: pypi" in pypi
    assert "id-token: write" in pypi
    assert "contents: read" in pypi
    assert "secrets." not in pypi
    assert "python -m build" not in pypi
    assert "actions/checkout" not in pypi
    assert "name: packages" in pypi
    assert "name: checksums" not in pypi


def test_templates_are_packaged_resources(monkeypatch):
    names = (
        "clonegram.service",
        "clonegram-alert.service",
        "clonegram-alert.timer",
        "clonegram-prune.service",
        "clonegram-prune.timer",
        "clonegram-backup.service",
        "clonegram-backup.timer",
    )
    for name in names:
        path = systemd_units.template(name)
        assert path.is_file()
        assert systemd_units.read_template(path).strip()
    monkeypatch.setattr(install, "REPO", "/repo")
    monkeypatch.setattr(install.paths, "BASE", "/data")
    assert "WorkingDirectory=/repo" in install._unit_text("clonegram.service", "auto")
    monkeypatch.setattr(alert, "REPO", "/repo")
    monkeypatch.setattr(alert.paths, "BASE", "/data")
    assert "WorkingDirectory=/repo" in alert._unit_text(alert.SERVICE_TEMPLATE)
    monkeypatch.setattr(logs, "REPO", "/repo")
    monkeypatch.setattr(logs.paths, "BASE", "/data")
    prune = logs._unit_text(logs.SERVICE_TEMPLATE, days=5)
    assert "--days 5" in prune
    assert "{{DAYS}}" not in prune
    monkeypatch.setattr(backup, "REPO", "/repo")
    monkeypatch.setattr(backup.paths, "BASE", "/data")
    assert "WorkingDirectory=/repo" in backup._unit_text(backup.SERVICE_TEMPLATE)

import os
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from typer.testing import CliRunner

import mindavatar
from mindavatar.doors.cli import app

runner = CliRunner()


def test_cli_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"mindavatar {version('mindavatar')}"


def test_package_version_matches_installed() -> None:
    assert mindavatar.__version__ == version("mindavatar")


def test_output_is_utf8_even_on_a_legacy_code_page(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "PYTHONIOENCODING": "cp1251",
        "MINDAVATAR_LIBRARY": str(tmp_path / "library"),
        "MINDAVATAR_AVATARS": str(tmp_path / "avatars"),
    }
    code = "from mindavatar.doors.cli import app; app()"

    def cli(*args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run([sys.executable, "-c", code, *args], env=env, capture_output=True)

    assert cli("library", "init", "--json").returncode == 0
    created = cli(
        "avatar",
        "create",
        "--avatar-id",
        "ada-example",
        "--name",
        "Ada \u4f8b \u00fc",
        "--summary",
        "A made-up engineer.",
        "--public-figure-note",
        "Made up for tests.",
        "--json",
    )
    assert created.returncode == 0, created.stderr.decode("utf-8", "replace")
    listed = cli("avatar", "list", "--json")
    assert listed.returncode == 0, listed.stderr.decode("utf-8", "replace")
    assert "Ada \u4f8b \u00fc" in listed.stdout.decode("utf-8")

import os

from typer.testing import CliRunner

from minutes import __version__
from minutes.cli import app

runner = CliRunner()


def test_cli_help() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Usage:" in result.output
    assert "Local-first meeting assistant CLI." in result.output


def test_commands_create_files_only_the_owner_can_read() -> None:
    before = os.umask(0o022)
    try:
        # Any command runs the callback first; this one then stops at its missing argument.
        runner.invoke(app, ["search"])
        assert os.umask(0o022) == 0o077
    finally:
        os.umask(before)


def test_package_version() -> None:
    assert __version__

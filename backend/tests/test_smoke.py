from typer.testing import CliRunner

from minutes import __version__
from minutes.cli import app

runner = CliRunner()


def test_cli_help() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Usage:" in result.output
    assert "Local-first meeting assistant CLI." in result.output


def test_package_version() -> None:
    assert __version__

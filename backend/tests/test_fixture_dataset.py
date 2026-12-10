from typer.testing import CliRunner

from minutes.cli import app
from minutes.fixtures.cases import CASES
from minutes.fixtures.cli import DEFAULT_DIR

runner = CliRunner()


def test_committed_fixture_scripts_are_valid() -> None:
    """The golden dataset itself: every case has a script and every script passes."""
    result = runner.invoke(app, ["fixtures", "check"])
    assert result.exit_code == 0, result.output
    folders = {p.parent.name for p in DEFAULT_DIR.glob("*/script.json")}
    assert folders == {c.id for c in CASES}

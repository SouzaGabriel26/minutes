"""`minutes fixtures ...`: generate and check the fixture scripts.

A Typer sub-app mounted by `minutes.cli`, kept in its own module so other
commands can be added to the CLI without touching this one.
"""

import logging
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.fixtures.cases import CASES, case_by_id
from minutes.fixtures.generator import GenerationFailed, ScriptGenerator, case_problems
from minutes.fixtures.ground_truth import problems
from minutes.formats.script_json import decode_script, encode_script
from minutes.ports.llm import LLMError

# backend/src/minutes/fixtures/cli.py -> the repository root. The package is only
# ever run from the checkout (uv installs it in editable mode), never as a wheel.
DEFAULT_DIR = Path(__file__).resolve().parents[4] / "fixtures" / "meetings"

app = typer.Typer(help="Synthetic fixture meetings.", no_args_is_help=True)

OutDir = Annotated[
    Path,
    typer.Option(
        "--dir", help="Folder holding one folder per fixture.", show_default="fixtures/meetings"
    ),
]


@app.command()
def generate(
    cases: Annotated[
        list[str] | None, typer.Argument(help="Case ids. Default: every case.")
    ] = None,
    out: OutDir = DEFAULT_DIR,
    force: Annotated[bool, typer.Option(help="Replace scripts that already exist.")] = False,
    model: Annotated[str | None, typer.Option(help="Model for claude -p.")] = None,
) -> None:
    """Write fixtures/meetings/<case>/script.json with an LLM (claude -p)."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        selected = [case_by_id(c) for c in cases] if cases else list(CASES)
    except KeyError as e:
        raise typer.BadParameter(str(e.args[0])) from e
    generator = ScriptGenerator(ClaudeCLI(model=model))
    failed = 0
    for case in selected:
        path = out / case.id / "script.json"
        if path.exists() and not force:
            typer.echo(f"skip {case.id}: {path} exists (use --force to replace it)")
            continue
        typer.echo(f"STATUS Generating {case.id}")
        try:
            script = generator.generate(case)
        except (GenerationFailed, LLMError) as e:
            typer.echo(str(e), err=True)
            failed += 1
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(encode_script(script), encoding="utf-8")
        tmp.replace(path)  # atomic: a killed run never leaves half a script
        typer.echo(f"wrote {path}")
    if failed:
        raise typer.Exit(1)


@app.command()
def check(out: OutDir = DEFAULT_DIR) -> None:
    """Validate every fixtures/meetings/*/script.json against the schema and checks."""
    paths = sorted(out.glob("*/script.json"))
    if not paths:
        typer.echo(f"no scripts in {out}", err=True)
        raise typer.Exit(1)
    bad = 0
    for path in paths:
        found = script_file_problems(path)
        typer.echo(f"{'ok  ' if not found else 'FAIL'} {path.parent.name}")
        for p in found:
            typer.echo(f"     - {p}")
        bad += bool(found)
    if bad:
        raise typer.Exit(1)


def script_file_problems(path: Path) -> list[str]:
    try:
        script = decode_script(path.read_text(encoding="utf-8"))
    except ValueError as e:
        return [f"invalid script.json: {e}"]
    found = problems(script)
    if script.id != path.parent.name:
        found.append(f"id {script.id!r} does not match its folder {path.parent.name!r}")
    try:
        found += case_problems(script, case_by_id(script.id))
    except KeyError:
        pass  # a hand-written fixture outside the catalogue is fine
    return found

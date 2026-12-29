"""`minutes fixtures ...`: generate, check and render the fixture scripts.

A Typer sub-app mounted by `minutes.cli`, kept in its own module so other
commands can be added to the CLI without touching this one.
"""

import logging
from array import array
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.adapters.macos_say import MacOSSay
from minutes.fixtures.cases import CASES, case_by_id, conditions_for
from minutes.fixtures.generator import GenerationFailed, ScriptGenerator, case_problems
from minutes.fixtures.ground_truth import problems
from minutes.fixtures.library import library_problems
from minutes.fixtures.render import RenderError, Variant, render, write_meeting
from minutes.formats.script_json import decode_script, encode_script
from minutes.ports.llm import LLMError
from minutes.ports.speech import SpeechError, SpeechSynthesizer, Voice

# backend/src/minutes/fixtures/cli.py -> the repository root. The package is only
# ever run from the checkout (uv installs it in editable mode), never as a wheel.
REPO = Path(__file__).resolve().parents[4]
DEFAULT_DIR = REPO / "fixtures" / "meetings"
DEFAULT_LIBRARY_DIR = REPO / "fixtures" / "library"
# Rendered audio is regenerated on demand and gitignored: it depends on the voices
# installed on the machine and adds tens of megabytes per rendering.
DEFAULT_RENDER_DIR = REPO / "fixtures" / "rendered"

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
def check(
    out: OutDir = DEFAULT_DIR,
    library: Annotated[
        Path,
        typer.Option(help="The question dataset's folder.", show_default="fixtures/library"),
    ] = DEFAULT_LIBRARY_DIR,
) -> None:
    """Validate every fixtures/meetings/*/script.json and the question dataset in
    fixtures/library/ against their schemas and checks."""
    paths = sorted(out.glob("*/script.json"))
    if not paths:
        typer.echo(f"no scripts in {out}", err=True)
        raise typer.Exit(1)
    results = [(path.parent.name, script_file_problems(path)) for path in paths]
    results.append(("library", library_problems(library)))
    for name, found in results:
        typer.echo(f"{'ok  ' if not found else 'FAIL'} {name}")
        for p in found:
            typer.echo(f"     - {p}")
    if any(found for _, found in results):
        raise typer.Exit(1)


@app.command(name="render")
def render_cmd(
    cases: Annotated[
        list[str] | None, typer.Argument(help="Case ids. Default: every script in --dir.")
    ] = None,
    scripts: OutDir = DEFAULT_DIR,
    out: Annotated[
        Path,
        typer.Option(
            "--out",
            help="Folder for the meetings, as <out>/<variant>/<case>/.",
            show_default="fixtures/rendered",
        ),
    ] = DEFAULT_RENDER_DIR,
    variants: Annotated[
        list[Variant] | None,
        typer.Option("--variant", help="headset, or speakers (echo). Default: both."),
    ] = None,
) -> None:
    """Speak each script with macOS `say` into a meeting folder the pipeline can transcribe."""
    run_render(MacOSSay(), cases, scripts, out, variants or list(Variant))


def run_render(
    synth: SpeechSynthesizer,
    cases: list[str] | None,
    scripts: Path,
    out: Path,
    variants: list[Variant],
) -> None:
    if cases:
        paths = [scripts / c / "script.json" for c in cases]
    else:
        paths = sorted(scripts.glob("*/script.json"))
    if not paths:
        typer.echo(f"no scripts in {scripts}", err=True)
        raise typer.Exit(1)
    try:
        installed = _Installed(synth, synth.voices())
    except SpeechError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    failed = 0
    for path in paths:
        try:
            script = decode_script(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            typer.echo(f"{path}: {e}", err=True)
            failed += 1
            continue
        if found := problems(script):
            typer.echo(f"{path}: {'; '.join(found)}", err=True)
            failed += 1
            continue
        for variant in variants:
            typer.echo(f"STATUS Rendering {script.id} ({variant})")
            folder = out / variant / script.id
            try:
                rendered = render(script, installed, variant, conditions=conditions_for(script.id))
            except (RenderError, SpeechError) as e:
                typer.echo(f"{script.id}: {e}", err=True)
                failed += 1
                break  # the other variant would fail the same way
            try:
                write_meeting(rendered, folder)
            except OSError as e:
                typer.echo(f"{script.id}: cannot write {folder}: {e}", err=True)
                failed += 1
                continue
            voices = ", ".join(f"{p}={v.name}" for p, v in rendered.voices.items())
            typer.echo(f"wrote {folder} ({voices})")
    if failed:
        raise typer.Exit(1)


class _Installed:
    """Lists the voices once per run instead of once per script."""

    def __init__(self, synth: SpeechSynthesizer, installed: list[Voice]) -> None:
        self._synth = synth
        self._installed = installed

    def voices(self) -> list[Voice]:
        return self._installed

    def synthesize(self, text: str, voice: Voice) -> array:
        return self._synth.synthesize(text, voice)


def script_file_problems(path: Path) -> list[str]:
    try:
        script = decode_script(path.read_text(encoding="utf-8"))
    except ValueError as e:
        return [f"invalid script.json: {e}"]
    found = problems(script)
    # Turn times belong to one rendering (fixtures/rendered/), never to the dataset.
    found += [
        f"turn {t.id} has times; committed scripts have none"
        for t in script.turns
        if t.start_ms is not None
    ]
    if script.id != path.parent.name:
        found.append(f"id {script.id!r} does not match its folder {path.parent.name!r}")
    try:
        found += case_problems(script, case_by_id(script.id))
    except KeyError:
        pass  # a hand-written fixture outside the catalogue is fine
    return found

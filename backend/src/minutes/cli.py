"""CLI entrypoint for the Minutes backend.

Thin adapter over core modules; keep domain and pipeline logic out of this file.
"""

import os

import typer

# all_cli registers `minutes eval` itself on the eval app, so import it from there.
from minutes.evals.all_cli import app as eval_app
from minutes.evals.cost_cli import cost
from minutes.evals.run_cli import run
from minutes.fixtures.cli import app as fixtures_app
from minutes.rag.chat_cli import ask, serve
from minutes.rag.cli import index, search
from minutes.rag.enrich_cli import enrich, prepare
from minutes.summary.cli import summarize
from minutes.transcription.cli import transcribe

app = typer.Typer(
    name="minutes",
    help="Local-first meeting assistant CLI.",
    no_args_is_help=True,
)


@app.callback()
def main() -> None:
    # What the commands write holds what people said in meetings: only its owner reads it.
    os.umask(0o077)


app.add_typer(fixtures_app, name="fixtures")
# Registered here, not with the other evals: a change to their modules asks for a new
# recorded run of evals whose numbers this command cannot move.
eval_app.command()(cost)
app.add_typer(eval_app, name="eval")
app.command()(transcribe)
app.command()(summarize)
app.command()(run)
app.command()(enrich)
app.command()(prepare)
app.command()(index)
app.command()(search)
app.command()(ask)
app.command()(serve)

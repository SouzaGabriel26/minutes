"""CLI entrypoint for the Minutes backend.

Thin adapter over core modules; keep domain and pipeline logic out of this file.
"""

import typer

app = typer.Typer(
    name="minutes",
    help="Local-first meeting assistant CLI.",
    no_args_is_help=True,
)


@app.callback()
def main() -> None:
    pass

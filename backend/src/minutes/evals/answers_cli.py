"""`minutes eval answers`: the real chat asked the question dataset, scored and compared
with its baseline (`evals/baselines/answers.json`).

It spends the owner's Claude subscription: about 860,000 tokens a round. So it goes on
from where a stopped run was, as long as the code and the models are the same, and
`--max-tokens` stops it by itself.
"""

import logging
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated

import typer

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.adapters.llama_server import DEFAULT_EMBEDDING_MODEL, EMBEDDING_MODELS, LlamaServer
from minutes.domain.library import Library, Question
from minutes.evals import critical
from minutes.evals.answer_judge import AnswerJudgeError, LLMAnswerJudge
from minutes.evals.answers import AnswerScore, Graded, OverBudget, Row, compared, problem, score
from minutes.evals.answers_json import (
    AnswersRun,
    decode_answers,
    decode_progress,
    encode_answers,
    encode_progress,
    encode_row,
)
from minutes.evals.retrieval_cli import BASELINE as RETRIEVAL_BASELINE
from minutes.evals.retrieval_cli import DEFAULT_LIBRARY, REPO
from minutes.fixtures.library import LIBRARY, MEETINGS
from minutes.formats.library_json import decode_library
from minutes.ports.embedder import EmbedderError
from minutes.ports.llm import LLMError
from minutes.ports.search_index import SearchIndexError
from minutes.rag.cli import stop_on_sigterm

BASELINE = RETRIEVAL_BASELINE.with_name("answers.json")
# Gitignored: the answers so far, and the last run that ended.
PROGRESS = REPO / "evals" / "runs" / "answers" / "progress.jsonl"
LAST_RUN = PROGRESS.with_name("last-run.json")
# Everything that can stop a run and is not a wrong answer. Running again goes on from there.
STOPPED = (
    OverBudget,
    LLMError,
    AnswerJudgeError,
    EmbedderError,
    SearchIndexError,
    critical.GitError,
    OSError,
    ValueError,
    sqlite3.Error,
)

JudgeModel = Annotated[
    str | None, typer.Option(help="Model for the judge's claude -p. Default: the CLI's own.")
]
MaxTokens = Annotated[
    int | None,
    typer.Option(
        min=1,
        help="Stop when this run has spent so many tokens. The same command again goes on from "
        "there, with as many again.",
    ),
]


def answers(
    only: Annotated[
        list[str] | None,
        typer.Argument(help="Question ids, to look at a few. Default: all, and only then --save."),
    ] = None,
    rounds: Annotated[int, typer.Option(min=1, help="Times every question is asked.")] = 1,
    llm: Annotated[
        str | None, typer.Option(help="Claude model that answers. Default: the chat's.")
    ] = None,
    judge_model: JudgeModel = None,
    max_tokens: MaxTokens = None,
    restart: Annotated[
        bool, typer.Option("--restart", help="Forget the answers of a run that stopped.")
    ] = False,
    save: Annotated[bool, typer.Option(help="Write this run as the baseline.")] = False,
) -> None:
    """Ask the chat every question of the dataset and score its answers: right facts, exact
    counts, refusals, "not found" and citations, next to the same questions with the whole
    meeting in the prompt. Reported; `minutes eval` is what gates them."""
    stop_on_sigterm()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    if save and only:
        raise typer.BadParameter("--save records every question; drop the ids")
    if save and llm is not None:
        raise typer.BadParameter("--save records the model the chat uses; drop --llm")
    try:
        library = read_library()
        run = run_answers(library, rounds, llm, judge_model, max_tokens, restart, only)
    except STOPPED as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    typer.echo("")
    for line in [*report_lines(run), "", *baseline_lines(run, library)]:
        typer.echo(line)
    if save:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(encode_answers(run, _now()), encoding="utf-8")
        typer.echo(f"\nwrote {BASELINE}")


def read_library() -> Library:
    """Raises OSError or ValueError."""
    return decode_library((DEFAULT_LIBRARY / LIBRARY).read_text(encoding="utf-8"))


def _embedder() -> LlamaServer:
    return LlamaServer(EMBEDDING_MODELS[DEFAULT_EMBEDDING_MODEL])


def run_answers(
    library: Library,
    rounds: int = 1,
    llm: str | None = None,
    judge_model: str | None = None,
    max_tokens: int | None = None,
    restart: bool = False,
    only: Sequence[str] | None = None,
) -> AnswersRun:
    """Raises one of `STOPPED`."""
    # Here, not above: LangGraph takes a while to load, and every job of the app loads this
    # file through the command line.
    from minutes.evals.answers_run import ask_all
    from minutes.rag.chat import CHAT_MODEL, chat_llm

    llm = llm or CHAT_MODEL
    questions = _chosen(library, only)
    # The code and the models: answers made with others are not of the same run.
    made_with = f"{critical.fingerprint(REPO, critical.ANSWERS)} {llm} {judge_model}"
    done: list[Row] = []
    later: list[Row] = []  # of rounds this run does not ask for: paid for, so kept
    if not only:
        PROGRESS.parent.mkdir(parents=True, exist_ok=True)
        if PROGRESS.exists() and not restart:
            text = PROGRESS.read_text(encoding="utf-8")
            found = decode_progress(text, made_with, library)
            done = [r for r in found if r.round <= rounds]
            later = [r for r in found if r.round > rounds]
            if done:
                typer.echo(f"STATUS Going on from {len(done)} answers of the run that stopped")
        # Written again whole: a line cut by a kill would spoil the next one.
        _write_progress(made_with, [*done, *later])

    def save(row: Row) -> None:
        if not only:
            with PROGRESS.open("a", encoding="utf-8") as file:
                file.write(encode_row(row))

    rows, chat_models, judge_models = ask_all(
        library,
        DEFAULT_LIBRARY / MEETINGS,
        questions,
        rounds,
        chat_llm(llm),
        LLMAnswerJudge,
        ClaudeCLI(model=judge_model, safe_mode=True),
        _embedder(),
        done,
        save,
        max_tokens,
        status=lambda text: typer.echo(f"STATUS {text}"),
    )
    run = AnswersRun(
        tuple(rows),
        ", ".join(sorted(chat_models)) or llm,
        ", ".join(sorted(judge_models)) or judge_model,
    )
    if not only:
        LAST_RUN.write_text(encode_answers(run, _now()), encoding="utf-8")
        if later:
            _write_progress(made_with, later)
        else:
            PROGRESS.unlink()  # it ended: the next run asks again
    return run


def _write_progress(made_with: str, rows: Sequence[Row]) -> None:
    text = encode_progress(made_with) + "".join(map(encode_row, rows))
    PROGRESS.write_text(text, encoding="utf-8")


def _chosen(library: Library, only: Sequence[str] | None) -> list[Question]:
    if not only:
        return list(library.questions)
    known = {q.id: q for q in library.questions}
    if unknown := [i for i in only if i not in known]:
        raise ValueError(f"no question {', '.join(unknown)} in the dataset")
    return [known[i] for i in dict.fromkeys(only)]


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


# --- the report ---

_TITLES = {
    "correct": "right",
    "facts": "facts",
    "counts": "counts",
    "refusals": "refused",
    "not_found": "not found",
    "citations": "cit. valid",
    "evidence": "cit. proves",
    "searches": "tools",
    "first_words_seconds": "1st words",
    "seconds": "seconds",
    "tokens": "tokens",
}
_PLAIN = {"searches": ".1f", "first_words_seconds": ".1f", "seconds": ".1f", "tokens": ",.0f"}
HEADER = "".join(f"{title:>12}" for title in _TITLES.values())


def _cells(s: AnswerScore) -> str:
    values = s.metrics()
    return "".join(
        f"{'–' if values[m] is None else format(values[m], _PLAIN.get(m, '.0%')):>12}"
        for m in _TITLES
    )


def report_lines(run: AnswersRun) -> list[str]:
    lines = [f"Answers by {run.chat_model}, judged by {run.judge_model}", f"{'':<16}{HEADER}"]
    lines += [f"{f'round {i}':<16}{_cells(s)}" for i, s in enumerate(run.scores, 1)]
    lines += ["", *comparison_lines(run)]
    for whole in (False, True):
        wrong = problem_lines(run, whole)
        if wrong:
            title = "Wrong with the whole meeting:" if whole else "Wrong answers:"
            lines += ["", title, *(f"  {w}" for w in wrong)]
    return lines


def comparison_lines(run: AnswersRun) -> list[str]:
    """The chat against the whole meeting in the prompt, on the questions both answered."""
    whole = [g for graded in run.rounds(whole=True) for g in graded]
    chat = [g for graded in run.rounds() for g in graded if compared(g.question)]
    if not whole or not chat:
        return []
    return [
        f"Questions asked inside a meeting: {right_of(chat)} right by searching, "
        f"{right_of(whole)} with the whole meeting",
        f"{'':<16}{HEADER}",
        f"{'searching':<16}{_cells(score(chat))}",
        f"{'whole meeting':<16}{_cells(score(whole))}",
    ]


def right_of(graded: Sequence[Graded]) -> str:
    return f"{sum(g.right for g in graded)} of {len(graded)}"


def problem_lines(run: AnswersRun, whole: bool = False) -> list[str]:
    rounds = run.rounds(whole)
    return [
        f"{g.question.id}{f' (round {n})' if len(rounds) > 1 else ''}: {why}"
        for n, graded in enumerate(rounds, 1)
        for g in graded
        if (why := problem(g)) is not None
    ]


def load_baseline(library: Library) -> AnswersRun | None:
    """Raises OSError or ValueError for a baseline that cannot be read."""
    if not BASELINE.exists():
        return None
    return decode_answers(BASELINE.read_text(encoding="utf-8"), library)


def baseline_lines(run: AnswersRun, library: Library) -> list[str]:
    try:
        before = load_baseline(library)
    except (OSError, ValueError) as e:
        return [f"cannot read the baseline in {BASELINE}: {e}"]
    if before is None:
        return ["No baseline yet: save one with --save"]
    if before.questions != run.questions:
        return ["Not the baseline's questions, so not compared"]
    lines = [f"Baseline: {before.chat_model}, judged by {before.judge_model}"]
    return lines + [f"{f'round {i}':<16}{_cells(s)}" for i, s in enumerate(before.scores, 1)]

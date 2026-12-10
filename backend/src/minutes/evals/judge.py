"""Matches a summary's decisions and action items to a script's ground truth.

`Judge` is the comparator interface; `LLMJudge` is the one implementation, an
LLM through the `LLMProvider` port (today `claude -p`, the user's own account,
no API key). It lists every bullet of the summary's Decisions and Action items
sections and names the ground-truth items each bullet states. Precision and
recall are then counted in code (`evals.summary`), never by the LLM.

Why bullets, not a found/not-found per gold item: one list gives both metrics
from the same answer, so a bullet cannot count as a match for recall and as an
extra for precision at once.
"""

from dataclasses import dataclass
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from minutes.domain.script import MeetingScript
from minutes.ports.llm import LLMProvider, LLMRequest

# An invalid answer (unknown ids, wrong shape) is rare; one retry is enough.
MAX_ATTEMPTS = 2

SYSTEM_PROMPT = """\
You grade a meeting summary against the meeting's ground truth. Return only the \
JSON object the schema describes.

The summary is Markdown. Find its decisions section and its action items section \
(their headings may be in another language, e.g. "Decisões", "Itens de ação"). \
List every bullet of each section, in order, copied verbatim, in "text". Bullets \
anywhere else in the summary are not listed. A missing section is an empty list.

For each bullet, "matches" holds the ids of the ground-truth items of the same \
kind that the bullet states: decisions are D1, D2, ...; action items are A1, A2, \
... Rules:
- A decision matches when the bullet states the same choice, in any words or \
language. Extra detail is fine; a different or weaker choice is not.
- An action item matches when the task is the same in substance and the owner \
is the same person. "Me" in the summary is the participant marked (you). A \
speaker label such as "Them (Speaker 2)" matches only if it clearly refers to \
the owner. The due date does not affect the match.
- A bullet may match several items when it states all of them. A bullet that \
states none (an invented item, an open question, a status update) has an empty \
"matches".
"""


@dataclass(frozen=True, slots=True)
class SummaryItem:
    """One bullet of the summary and the ground-truth ids it states."""

    text: str
    matches: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Judgment:
    decisions: tuple[SummaryItem, ...]
    action_items: tuple[SummaryItem, ...]
    judge_model: str | None = None


class JudgeError(RuntimeError):
    """The judge gave no valid answer."""


class Judge(Protocol):
    def judge(self, script: MeetingScript, summary: str) -> Judgment:
        """Raises `JudgeError` (or the provider's `LLMError`) when no answer came back."""
        ...


def decision_ids(script: MeetingScript) -> list[str]:
    return [f"D{i}" for i in range(1, len(script.decisions) + 1)]


def action_item_ids(script: MeetingScript) -> list[str]:
    return [f"A{i}" for i in range(1, len(script.action_items) + 1)]


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class _ItemJson(_Model):
    text: Annotated[str, Field(description="The bullet, verbatim.")]
    matches: Annotated[list[str], Field(description="Ground-truth ids the bullet states.")]


class _AnswerJson(_Model):
    decisions: list[_ItemJson]
    action_items: list[_ItemJson]


def build_prompt(script: MeetingScript, summary: str) -> str:
    names = {p.id: p.name for p in script.participants}
    people = "\n".join(
        f"- {p.name}, {p.role}{' (you)' if p.id == script.you else ''}" for p in script.participants
    )
    decisions = "\n".join(
        f"- {i}: {d.text}" for i, d in zip(decision_ids(script), script.decisions, strict=True)
    )
    actions = "\n".join(
        f"- {i}: {names.get(a.owner, a.owner)}: {a.task}"
        + (f" (due {a.due.isoformat()})" if a.due else "")
        for i, a in zip(action_item_ids(script), script.action_items, strict=True)
    )
    return (
        f"Meeting: {script.title}, on {script.date.isoformat()}.\n\n"
        f"Participants:\n{people}\n\n"
        f"Ground-truth decisions:\n{decisions or '(none)'}\n\n"
        f"Ground-truth action items:\n{actions or '(none)'}\n\n"
        f"Summary:\n<summary>\n{summary}\n</summary>\n"
    )


def parse_answer(text: str, script: MeetingScript) -> Judgment:
    """Raises ValueError on a malformed answer or an id of the wrong kind."""
    answer = _AnswerJson.model_validate_json(text)
    problems: list[str] = []

    def items(found: list[_ItemJson], valid: list[str], kind: str) -> tuple[SummaryItem, ...]:
        for item in found:
            unknown = [m for m in item.matches if m not in valid]
            problems.extend(f"{kind} bullet {item.text!r}: unknown id {m!r}" for m in unknown)
        return tuple(SummaryItem(i.text, tuple(dict.fromkeys(i.matches))) for i in found)

    judgment = Judgment(
        items(answer.decisions, decision_ids(script), "decision"),
        items(answer.action_items, action_item_ids(script), "action item"),
    )
    if problems:
        raise ValueError("; ".join(problems))
    return judgment


class LLMJudge:
    def __init__(self, llm: LLMProvider, max_attempts: int = MAX_ATTEMPTS) -> None:
        self._llm = llm
        self._max_attempts = max_attempts

    def judge(self, script: MeetingScript, summary: str) -> Judgment:
        prompt = build_prompt(script, summary)
        schema = _AnswerJson.model_json_schema()
        error = ""
        for _ in range(self._max_attempts):
            response = self._llm.complete(
                LLMRequest(prompt=prompt, system=SYSTEM_PROMPT, json_schema=schema)
            )
            try:
                judgment = parse_answer(response.text, script)
            except (ValidationError, ValueError) as e:
                error = str(e)
                prompt = (
                    f"{build_prompt(script, summary)}\n"
                    f"Your previous answer was rejected: {error}\n"
                    f"Previous answer:\n{response.text}\n"
                )
                continue
            return Judgment(judgment.decisions, judgment.action_items, response.model)
        raise JudgeError(
            f"{script.id}: no valid judgment after {self._max_attempts} attempts: {error}"
        )

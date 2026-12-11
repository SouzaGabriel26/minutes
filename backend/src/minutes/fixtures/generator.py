"""Asks an LLM for a meeting script and keeps asking until it passes every check.

One structured call per attempt: the draft JSON Schema goes with the request,
the answer is validated by the schema, then by `ground_truth.problems` and the
case's own requirements. Any problem goes back to the LLM with its previous
answer, so it fixes the script instead of starting over.
"""

from minutes.domain.script import MeetingScript
from minutes.fixtures.cases import Case
from minutes.fixtures.ground_truth import problems
from minutes.formats.script_json import decode_draft, draft_json_schema
from minutes.ports.llm import LLMProvider, LLMRequest

# Fixing a script usually takes one retry; more than three means the case asks
# for something the model can't do, and a person should look at it.
MAX_ATTEMPTS = 3

SYSTEM_PROMPT = """\
You write scripts for synthetic meetings. Each script is read aloud by text-to-speech \
voices and recorded, then used as the ground truth to test a meeting transcription \
and summary tool. Return only the JSON object the schema describes.

How people talk:
- Write spoken language, as people really say it in this kind of meeting: short \
sentences, some hesitation, people reacting to each other. No stage directions, \
no narration, no markdown, no emojis, nothing in brackets. Only words a voice says.
- Turns are usually one to four sentences. Spell out numbers the way they are \
spoken when that reads more naturally.
- Mark a turn with overlaps_previous when it starts before the previous turn \
ends (an interruption or two people talking at once).

Ground truth (this is what the evals are scored against, so it must be exact):
- A decision is something the group agrees to do or not do. An action item is a \
task someone commits to, with an owner and, when one is said, a deadline.
- List every decision and every action item the meeting reaches, and nothing \
else. A clear "we won't do X" is a decision too. Talk that is not a decision or \
a commitment (ideas floated and left open, opinions, status updates) must not \
be listed and must not sound final.
- State each decision and each action item clearly inside one turn, and quote it: \
"turn" is that turn's id, "quote" is a verbatim excerpt (five to twenty words) \
of that turn's text.
- "owner" is the participant id of the person who will do the task. "due" is an \
absolute date (YYYY-MM-DD) computed from the meeting date when a deadline is \
said, otherwise null.
- "notes" are three to six short notes the person recording ("you") types during \
the meeting, terse and in the meeting's language, each after the turn it reacts to.
"""

_LANGUAGE = {"pt": "Brazilian Portuguese", "en": "English"}


class GenerationFailed(Exception):
    def __init__(self, case_id: str, attempts: int, problems: list[str]) -> None:
        listed = "\n".join(f"- {p}" for p in problems)
        super().__init__(f"{case_id}: no valid script after {attempts} attempts:\n{listed}")
        self.problems = problems


def case_problems(script: MeetingScript, case: Case) -> list[str]:
    """The case's own requirements, on top of `ground_truth.problems`."""
    found: list[str] = []
    if len(script.participants) != case.participants:
        found.append(
            f"there must be exactly {case.participants} participants, "
            f"got {len(script.participants)}"
        )
    low, high = case.turns
    if not low <= len(script.turns) <= high:
        found.append(f"there must be {low} to {high} turns, got {len(script.turns)}")
    if len(script.decisions) < case.min_decisions:
        found.append(f"there must be at least {case.min_decisions} decisions")
    if len(script.action_items) < case.min_action_items:
        found.append(f"there must be at least {case.min_action_items} action items")
    overlaps = sum(t.overlaps_previous for t in script.turns)
    if overlaps < case.min_overlaps:
        found.append(
            f"at least {case.min_overlaps} turns must overlap the previous one, got {overlaps}"
        )
    return found


def build_prompt(case: Case) -> str:
    rules = [
        f"Language: {_LANGUAGE[case.language]} (all text, including title and notes).",
        f"Meeting date: {case.on.isoformat()} ({case.on.strftime('%A')}).",
        f"Participants: exactly {case.participants}, including you.",
        f"Turns: {case.turns[0]} to {case.turns[1]}.",
        f"At least {case.min_decisions} decisions and {case.min_action_items} action items.",
    ]
    if case.min_overlaps:
        rules.append(f"At least {case.min_overlaps} turns with overlaps_previous set.")
    listed = "\n".join(f"- {r}" for r in rules)
    return f"Write the script for this meeting.\n\nScenario: {case.brief}\n\n{listed}\n"


class ScriptGenerator:
    def __init__(self, llm: LLMProvider, max_attempts: int = MAX_ATTEMPTS) -> None:
        self._llm = llm
        self._max_attempts = max_attempts

    def generate(self, case: Case) -> MeetingScript:
        """Raises `GenerationFailed` after `max_attempts` invalid answers and lets
        `LLMError` through, since retrying a failed call rarely helps."""
        prompt = build_prompt(case)
        found: list[str] = []
        for _ in range(self._max_attempts):
            answer = self._llm.complete(
                LLMRequest(
                    prompt=prompt,
                    system=SYSTEM_PROMPT,
                    json_schema=draft_json_schema(),
                    purpose="fixture",
                )
            ).text
            try:
                script = decode_draft(
                    answer, id=case.id, kind=case.kind, language=case.language, on=case.on
                )
            except ValueError as e:
                found = [f"the answer does not match the schema: {e}"]
            else:
                found = problems(script) + case_problems(script, case)
                if not found:
                    return script
            prompt = _retry_prompt(case, answer, found)
        raise GenerationFailed(case.id, self._max_attempts, found)


def _retry_prompt(case: Case, answer: str, found: list[str]) -> str:
    listed = "\n".join(f"- {p}" for p in found)
    return (
        f"{build_prompt(case)}\n"
        f"Your previous answer was rejected:\n{listed}\n\n"
        f"Previous answer:\n{answer}\n\n"
        "Return the whole corrected script."
    )

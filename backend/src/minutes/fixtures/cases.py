"""The fixture meetings to generate. Each case fixes what the evals need to cover
(kind, language, number of people, crosstalk) and leaves the story to the LLM.

Together they cover 1:1, daily standup, interview, a group of 4+ and crosstalk,
in both Portuguese and English. `group-en` is long enough (about six minutes of
speech) to span more than one audio chunk once rendered (#12).
"""

from dataclasses import dataclass
from datetime import date

from minutes.domain.script import MeetingKind, ScriptLanguage


@dataclass(frozen=True, slots=True)
class Case:
    id: str  # also the fixture folder name
    kind: MeetingKind
    language: ScriptLanguage
    on: date
    participants: int  # including "You"
    turns: tuple[int, int]  # inclusive range the script must fall in
    min_decisions: int
    min_action_items: int
    min_overlaps: int  # turns with overlaps_previous
    brief: str  # the scenario, in English; the LLM writes in `language`


CASES: tuple[Case, ...] = (
    Case(
        id="one-on-one-pt",
        kind=MeetingKind.ONE_ON_ONE,
        language="pt",
        on=date(2026, 11, 16),
        participants=2,
        turns=(24, 40),
        min_decisions=2,
        min_action_items=3,
        min_overlaps=0,
        brief=(
            "Weekly 1:1 at a Brazilian fintech. You are the engineering manager; the other "
            "person is a backend engineer on your team. They talk about a delayed "
            "payments-reconciliation project, an on-call week that went badly, and the "
            "engineer's wish to lead a project next quarter."
        ),
    ),
    Case(
        id="daily-en",
        kind=MeetingKind.DAILY,
        language="en",
        on=date(2026, 11, 17),
        participants=4,
        turns=(18, 32),
        min_decisions=1,
        min_action_items=3,
        min_overlaps=0,
        brief=(
            "Daily standup of a mobile app team. You are one of the engineers. Each person "
            "says what they did, what is next and what blocks them; a flaky CI pipeline and "
            "a release planned for this week come up."
        ),
    ),
    Case(
        id="interview-pt",
        kind=MeetingKind.INTERVIEW,
        language="pt",
        on=date(2026, 11, 18),
        participants=3,
        turns=(26, 44),
        min_decisions=1,
        min_action_items=2,
        min_overlaps=0,
        brief=(
            "Remote technical interview for a senior data engineer role. You are the hiring "
            "manager, with a colleague from the data team; the third person is the "
            "candidate. They cover the candidate's experience with streaming pipelines, a "
            "design question, and the candidate's questions. In the last minutes, after "
            "the candidate leaves the topic, the two interviewers agree on the next step."
        ),
    ),
    Case(
        id="group-en",
        kind=MeetingKind.GROUP,
        language="en",
        on=date(2026, 11, 19),
        participants=5,
        turns=(55, 80),
        min_decisions=3,
        min_action_items=5,
        min_overlaps=2,
        brief=(
            "Quarterly planning meeting of a product team: product manager, designer, two "
            "engineers and you (the tech lead). They choose between three candidate "
            "features for next quarter, discuss a staffing gap and a customer escalation, "
            "and leave with owners for the follow-ups. Some ideas are floated and left "
            "open."
        ),
    ),
    Case(
        id="crosstalk-pt",
        kind=MeetingKind.CROSSTALK,
        language="pt",
        on=date(2026, 11, 20),
        participants=4,
        turns=(30, 50),
        min_decisions=2,
        min_action_items=3,
        min_overlaps=8,
        brief=(
            "Heated incident review the morning after an outage of an e-commerce checkout. "
            "You run the meeting; an SRE, a backend engineer and the product owner keep "
            "interrupting and talking over each other about the root cause and whether to "
            "freeze deploys. Many turns are short interruptions."
        ),
    ),
    Case(
        id="one-on-one-en",
        kind=MeetingKind.ONE_ON_ONE,
        language="en",
        on=date(2026, 11, 23),
        participants=2,
        turns=(22, 36),
        min_decisions=2,
        min_action_items=3,
        min_overlaps=0,
        brief=(
            "Check-in call between you (a freelance developer) and a client who runs a "
            "small online bakery. They review the new ordering site, agree on the scope of "
            "a delivery-slots feature and its price, and set dates for the next deliveries."
        ),
    ),
)


def case_by_id(case_id: str) -> Case:
    for case in CASES:
        if case.id == case_id:
            return case
    raise KeyError(f"unknown case {case_id!r}; known: {', '.join(c.id for c in CASES)}")

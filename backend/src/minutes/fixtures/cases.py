"""The fixture meetings to generate. Each case fixes what the evals need to cover
(kind, language, number of people, crosstalk) and leaves the story to the LLM.

Together they cover 1:1, daily standup, interview, a group of 4+ and crosstalk,
in both Portuguese and English. `group-en` is long enough (about six minutes of
speech) to span more than one audio chunk once rendered (#12).

The last four are harder on purpose (#94), so the evals do not sit at their
ceiling: a call with a bad line (`Conditions.line`), heavy overlap between remote
voices, a meeting long enough for three audio chunks, and names that are
ambiguous, nicknames or said only once (for the speaker-name eval).
"""

from dataclasses import dataclass
from datetime import date

from minutes.domain.script import MeetingKind, ScriptLanguage
from minutes.fixtures.render import CallLine, Conditions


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
    conditions: Conditions = Conditions()  # how hard the rendering is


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
    Case(
        id="noisy-call-en",
        kind=MeetingKind.GROUP,
        language="en",
        on=date(2026, 11, 24),
        participants=4,
        turns=(30, 48),
        min_decisions=2,
        min_action_items=4,
        min_overlaps=3,
        brief=(
            "Escalation call between you (an account engineer at a software vendor), your "
            "support lead, and two people at a customer, a logistics company, who dial in "
            "from a noisy warehouse office on a bad connection. Their nightly data import "
            "keeps failing; people ask each other to repeat things, numbers are read out "
            "and confirmed, and the call ends with a workaround, a fix date and a follow-up "
            "call."
        ),
        # The other side's audio: a phone bridge from a noisy room, losing packets.
        conditions=Conditions(line=CallLine(noise_rms=700, narrowband=True, loss=0.02)),
    ),
    Case(
        id="overlap-en",
        kind=MeetingKind.CROSSTALK,
        language="en",
        on=date(2026, 11, 25),
        participants=5,
        turns=(40, 60),
        min_decisions=2,
        min_action_items=4,
        min_overlaps=18,
        brief=(
            "Launch go/no-go call for a new mobile app release, the day before launch. You "
            "chair it; a QA lead, a marketing manager, a backend engineer and a support "
            "manager talk over each other about a crash found that morning, the press "
            "embargo and support staffing. Interruptions often come from two remote people "
            "at once, and short back-channel replies (yeah, right, wait) overlap longer "
            "turns."
        ),
        # Interruptions reach twice as far back, so two voices share long stretches.
        conditions=Conditions(overlap_ms=3_000),
    ),
    Case(
        id="long-pt",
        kind=MeetingKind.GROUP,
        language="pt",
        on=date(2026, 11, 26),
        participants=5,
        turns=(100, 140),
        min_decisions=5,
        min_action_items=7,
        min_overlaps=4,
        brief=(
            "Monthly operations review of a regional chain of veterinary clinics. You are "
            "the operations director; the finance manager, the head veterinarian, the "
            "people manager and the IT coordinator each present their area. Long enough "
            "for three audio chunks (over ten minutes of speech): many topics, some "
            "decided, some floated and left open, and owners and dates for the follow-ups "
            "spread across the whole meeting, the last ones near the end."
        ),
    ),
    Case(
        id="names-pt",
        kind=MeetingKind.GROUP,
        language="pt",
        on=date(2026, 11, 27),
        participants=5,
        turns=(36, 56),
        min_decisions=2,
        min_action_items=4,
        min_overlaps=0,
        brief=(
            "Kickoff of a website redesign at a small publishing house. You are the project "
            "manager. Two of the others share a first name and are told apart only by a "
            "nickname for one and the surname for the other; another is called only by a "
            "nickname that is not her first name; the last one is named once, at the start, "
            "and never again. People who are not in the meeting are also mentioned by name, "
            "and some people are addressed by name right before someone else answers."
        ),
    ),
)


def case_by_id(case_id: str) -> Case:
    for case in CASES:
        if case.id == case_id:
            return case
    raise KeyError(f"unknown case {case_id!r}; known: {', '.join(c.id for c in CASES)}")


def conditions_for(case_id: str) -> Conditions:
    """A case's rendering conditions; a hand-written fixture outside the catalogue
    renders clean."""
    try:
        return case_by_id(case_id).conditions
    except KeyError:
        return Conditions()

"""The quote check: every summary item must quote a transcript line near its time."""

from minutes.domain.speaker import Speaker
from minutes.domain.summary import (
    ActionItem,
    Evidence,
    Highlight,
    SpeakerIdentity,
    StructuredSummary,
    Topic,
)
from minutes.domain.transcript import Note, Turn
from minutes.summary.evidence import (
    QUOTE_WINDOW_MS,
    drop_unsupported,
    evidence_problems,
    quote_found,
)

TURNS = [
    Turn(1_000, Speaker.you(), "Can you ship it on Friday?"),
    Turn(5_000, Speaker.them(1), "Sim, eu termino os testes até quinta-feira."),
    Turn(600_000, Speaker.them(2), "Hiring is paused until March."),
]


def test_exact_quote_at_its_line() -> None:
    assert quote_found(Evidence(1_000, "ship it on Friday"), TURNS)


def test_case_accents_and_punctuation_do_not_count() -> None:
    assert quote_found(Evidence(5_000, "TERMINO os testes ate quinta feira"), TURNS)


def test_a_neighbouring_time_is_accepted() -> None:
    assert quote_found(Evidence(5_000 + QUOTE_WINDOW_MS, "termino os testes"), TURNS)


def test_wrong_time_fails() -> None:
    assert not quote_found(Evidence(5_000, "Hiring is paused"), TURNS)


def test_missing_or_paraphrased_quote_fails() -> None:
    assert not quote_found(Evidence(1_000, "ship it on Monday"), TURNS)
    assert not quote_found(Evidence(1_000, "!!!"), TURNS)


def test_fragments_of_words_fail() -> None:
    assert not quote_found(Evidence(1_000, "hip it on Fri"), TURNS)


def test_quote_across_two_lines_fails() -> None:
    assert not quote_found(Evidence(1_000, "on Friday? Sim, eu termino"), TURNS)


SUMMARY = StructuredSummary(
    title="Sync",
    language="en",
    tldr="Ships Friday.",
    highlights=(
        Highlight("ship", "Ship date", "Friday.", Evidence(1_000, "ship it on Friday")),
        Highlight("budget", "Budget", "Invented.", Evidence(1_000, "budget is approved")),
        Highlight("hiring", "Hiring", "Not covered.", None),
    ),
    other_topics=(
        Topic("Hiring paused.", Evidence(600_000, "hiring is paused")),
        Topic("Office move.", Evidence(600_000, "we move offices")),
    ),
    action_items=(
        ActionItem("Them (Speaker 1)", "Finish tests", "Thursday", Evidence(5_000, "termino")),
        ActionItem("Me", "Book a room", None, Evidence(5_000, "book a room")),
    ),
)


def test_problems_name_each_unsupported_item() -> None:
    problems = evidence_problems(SUMMARY, TURNS)
    assert len(problems) == 3
    assert "highlight 'Budget'" in problems[0] and "00:00:01" in problems[0]
    assert "topic 'Office move.'" in problems[1]
    assert "action item Me — 'Book a room'" in problems[2]


def test_drop_unsupported_keeps_highlights_without_evidence() -> None:
    kept, problems = drop_unsupported(SUMMARY, TURNS)
    assert len(problems) == 3
    assert [h.evidence for h in kept.highlights] == [
        Evidence(1_000, "ship it on Friday"),
        None,
        None,
    ]
    assert [t.text for t in kept.other_topics] == ["Hiring paused."]
    assert [a.task for a in kept.action_items] == ["Finish tests"]
    assert evidence_problems(kept, TURNS) == []


def test_a_valid_summary_is_returned_unchanged() -> None:
    valid = StructuredSummary(
        "Sync",
        "en",
        "Ships Friday.",
        SUMMARY.highlights[::2],
        SUMMARY.other_topics[:1],
        SUMMARY.action_items[:1],
    )
    assert drop_unsupported(valid, TURNS) == (valid, [])


def test_a_speaker_name_whose_line_does_not_show_it_is_dropped_but_the_role_stays() -> None:
    summary = StructuredSummary(
        "Sync",
        "en",
        "x",
        (),
        (),
        (),
        speakers=(
            SpeakerIdentity("Them (Speaker 1)", "Bruno", "QA", Evidence(5_000, "Sim, eu termino")),
            SpeakerIdentity("Them (Speaker 2)", "Carla", "HR", Evidence(600_000, "Carla, hiring?")),
        ),
    )
    kept, problems = drop_unsupported(summary, TURNS)
    assert problems == [
        "speaker Them (Speaker 2) = 'Carla': quote 'Carla, hiring?' is not in a transcript "
        "line or note near 00:10:00"
    ]
    assert kept.speakers == (
        summary.speakers[0],
        SpeakerIdentity("Them (Speaker 2)", None, "HR", None),
    )


def test_a_note_can_name_a_speaker_but_not_support_an_item() -> None:
    notes = [Note(590_000, "Carla takes the hiring plan")]
    summary = StructuredSummary(
        "Sync",
        "en",
        "x",
        (),
        (Topic("Hiring plan.", Evidence(590_000, "takes the hiring plan")),),
        (),
        speakers=(
            SpeakerIdentity("Them (Speaker 2)", "Carla", None, Evidence(590_000, "Carla takes")),
        ),
    )
    kept, problems = drop_unsupported(summary, TURNS, notes)
    assert kept.speakers == summary.speakers
    assert kept.other_topics == ()
    assert problems == [
        "topic 'Hiring plan.': quote 'takes the hiring plan' is not in a transcript line "
        "near 00:09:50"
    ]

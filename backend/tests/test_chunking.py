"""A meeting split into search chunks."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from minutes.domain.chunk import ChunkKind, ChunkSpeaker, MeetingChunk
from minutes.domain.meeting import Meeting
from minutes.domain.script import MeetingScript
from minutes.domain.speaker import Speaker
from minutes.domain.speakers import SpeakerName
from minutes.domain.summary import (
    ActionItem,
    Evidence,
    Highlight,
    SpeakerIdentity,
    StructuredSummary,
    Topic,
)
from minutes.domain.transcript import Note, Turn
from minutes.evals.ideal_transcript import ideal_files
from minutes.fixtures.render import attendees_of
from minutes.formats.notes_md import decode_notes
from minutes.formats.script_json import decode_script
from minutes.formats.transcript_md import decode_transcript
from minutes.rag.chunking import CHARS_PER_TOKEN, MAX_CHUNK_TOKENS, chunk_meeting

START = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)
MEETING = Meeting("Sync", START, "en")
E = Evidence(5_000, "quote")
FIXTURES = sorted((Path(__file__).parents[2] / "fixtures" / "meetings").glob("*/script.json"))


def turns(*texts: str) -> list[Turn]:
    """You and Them in alternation, ten seconds apart."""
    sides = (Speaker.you(), Speaker.them())
    return [Turn(i * 10_000, sides[i % 2], text) for i, text in enumerate(texts)]


def of_kind(chunks: tuple[MeetingChunk, ...], kind: ChunkKind) -> list[MeetingChunk]:
    return [c for c in chunks if c.kind == kind]


def test_short_turns_are_joined_with_who_said_each() -> None:
    (chunk,) = chunk_meeting("m1", MEETING, turns("Ready?", "Yes.", "Go."))
    assert chunk == MeetingChunk(
        kind=ChunkKind.SPEECH,
        text="You: Ready?\nThem: Yes.\nYou: Go.",
        meeting_id="m1",
        title="Sync",
        started_at=START,
        speakers=(ChunkSpeaker("You", None), ChunkSpeaker("Them", None)),
        start_ms=0,
        end_ms=20_000,
    )


def test_a_full_chunk_ends_between_turns_and_the_next_starts_there() -> None:
    # "You: aaaa" and "Them: bbb" are 9 characters each: two fit in 20 with the newline.
    chunks = chunk_meeting("m1", MEETING, turns("aaaa", "bbb", "cccc", "ddd"), max_tokens=5)
    assert [c.text for c in chunks] == ["You: aaaa\nThem: bbb", "You: cccc\nThem: ddd"]
    assert [(c.start_ms, c.end_ms) for c in chunks] == [(0, 20_000), (20_000, 30_000)]


def test_the_last_turn_lasts_until_the_meeting_ends() -> None:
    ended = replace(MEETING, ended_at=START + timedelta(seconds=42))
    assert chunk_meeting("m1", ended, turns("Hi."))[0].end_ms == 42_000
    # An end before the last turn (a clock change) cannot turn the range around.
    early = replace(MEETING, ended_at=START + timedelta(seconds=3))
    assert chunk_meeting("m1", early, turns("Hi.", "Bye."))[0].end_ms == 10_000


def test_a_long_turn_is_split_at_sentences_and_stays_alone() -> None:
    long = "One two three. Four five six. Seven eight nine."
    chunks = chunk_meeting("m1", MEETING, turns("Hi.", long, "Ok."), max_tokens=9)
    assert [c.text for c in chunks] == [
        "You: Hi.",
        "Them: One two three. Four five six.",
        "Them: Seven eight nine.",
        "You: Ok.",
    ]
    # Every piece has the whole turn's time: the transcript has none inside it.
    assert [(c.start_ms, c.end_ms) for c in chunks[1:3]] == [(10_000, 20_000)] * 2


def test_a_long_turn_without_sentences_is_split_between_words_then_anywhere() -> None:
    words = " ".join(["word"] * 30)
    chunks = chunk_meeting("m1", MEETING, turns(words), max_tokens=5)
    assert all(len(c.text) <= 20 for c in chunks)
    assert " ".join(c.text.removeprefix("You: ") for c in chunks) == words

    chunks = chunk_meeting("m1", MEETING, turns("x" * 50), max_tokens=5)
    assert "".join(c.text.removeprefix("You: ") for c in chunks) == "x" * 50


def test_an_early_sentence_end_does_not_leave_a_tiny_piece() -> None:
    chunks = chunk_meeting("m1", MEETING, turns("Ok. " + "word " * 30), max_tokens=10)
    assert chunks[0].text == "You: Ok. word word word word word word"


def test_turns_out_of_order_keep_a_valid_range() -> None:
    said = [Turn(at, Speaker.you(), "Hi.") for at in (9_000, 1_000, 2_000)]
    (chunk,) = chunk_meeting("m1", MEETING, said)
    assert (chunk.start_ms, chunk.end_ms) == (1_000, 9_000)


def test_a_turn_of_exactly_the_limit_is_not_split() -> None:
    text = "y" * (20 - len("You: "))
    assert len(chunk_meeting("m1", MEETING, turns(text), max_tokens=5)) == 1


def test_each_note_is_its_own_chunk_and_nobody_said_it() -> None:
    notes = [Note(12_000, "budget?\nask Ana"), Note(15_000, "ship Friday"), Note(16_000, " ")]
    chunks = of_kind(chunk_meeting("m1", MEETING, turns("Hi."), notes), ChunkKind.NOTE)
    assert [(c.text, c.start_ms, c.end_ms, c.speakers) for c in chunks] == [
        ("budget?\nask Ana", 12_000, 12_000, ()),
        ("ship Friday", 15_000, 15_000, ()),
    ]


def test_without_notes_or_summary_there_is_only_speech() -> None:
    chunks = chunk_meeting("m1", MEETING, turns("Hi.", " "))
    assert [c.kind for c in chunks] == [ChunkKind.SPEECH]
    assert chunk_meeting("m1", MEETING, []) == ()


def test_each_summary_item_is_its_own_chunk() -> None:
    summary = StructuredSummary(
        title="Sync",
        language="en",
        tldr="Ships Friday.",
        highlights=(
            Highlight("ship", "Ship date", "Friday.", E),
            Highlight("lunch", "Lunch", "Not covered.", None),
        ),
        other_topics=(Topic("Hiring is paused.", E),),
        action_items=(ActionItem("Me", "Book a room", "Monday", E),),
    )
    chunks = chunk_meeting("m1", MEETING, [], summary=summary)
    assert [(c.kind, c.text, c.start_ms) for c in chunks] == [
        (ChunkKind.SUMMARY, "Ships Friday.", None),
        (ChunkKind.SUMMARY, "Ship date\nFriday.", 5_000),
        (ChunkKind.SUMMARY, "Lunch\nNot covered.", None),
        (ChunkKind.SUMMARY, "Hiring is paused.", 5_000),
        (ChunkKind.ACTION_ITEM, "You: Book a room (Monday)", 5_000),
    ]
    assert [c.speakers for c in chunks] == [(), (), (), (), (ChunkSpeaker("You", None),)]


def test_blank_summary_texts_are_left_out() -> None:
    summary = StructuredSummary("S", "en", " ", (), (Topic(" ", E),), ())
    assert chunk_meeting("m1", MEETING, [], summary=summary) == ()


def test_names_come_from_the_attendees_and_the_shown_speaker_names() -> None:
    meeting = replace(MEETING, attendees=("Ana Souza", "Marcus Webb", "Lucas"))
    names = (
        SpeakerName("Them (Speaker 1)", "Marcus Webb", "user", 1.0, True),
        SpeakerName("Them (Speaker 2)", "Lucas", "inferred", 0.6, False),
    )
    said = [
        Turn(0, Speaker.you(), "Hi."),
        Turn(1_000, Speaker.them(1), "Hello."),
        Turn(2_000, Speaker.them(2), "Hey."),
    ]
    (chunk,) = chunk_meeting("m1", meeting, said, names=names)
    # Lucas is only a guess the app does not show, so the label stays.
    assert chunk.text == "Ana Souza: Hi.\nMarcus Webb: Hello.\nThem (Speaker 2): Hey."
    assert chunk.speakers == (
        ChunkSpeaker("You", "Ana Souza"),
        ChunkSpeaker("Them (Speaker 1)", "Marcus Webb"),
        ChunkSpeaker("Them (Speaker 2)", None),
    )


def test_me_as_the_first_attendee_is_not_a_name() -> None:
    meeting = replace(MEETING, attendees=("Me", "Marcus Webb"))
    (chunk,) = chunk_meeting("m1", meeting, turns("Hi."))
    assert chunk.text == "You: Hi."
    assert chunk.speakers == (ChunkSpeaker("You", None),)


@pytest.mark.parametrize(
    ("owner", "expected"),
    [
        ("Me", ChunkSpeaker("You", "Ana Souza")),
        ("Ana", ChunkSpeaker("You", "Ana Souza")),
        ("Them (Speaker 1)", ChunkSpeaker("Them (Speaker 1)", "Marcus Webb")),
        ("Marcus", ChunkSpeaker("Them (Speaker 1)", "Marcus Webb")),
        ("Them (Speaker 9)", ChunkSpeaker("Them (Speaker 9)", None)),
        # Two labels are Lia (one voice split in two): which one is not known.
        ("Lia", ChunkSpeaker(None, "Lia")),
        ("Someone Else", ChunkSpeaker(None, "Someone Else")),
    ],
)
def test_an_action_item_owner_is_matched_to_its_speaker(owner: str, expected: ChunkSpeaker) -> None:
    meeting = replace(MEETING, attendees=("Ana Souza", "Marcus Webb", "Lia"))
    names = tuple(
        SpeakerName(f"Them (Speaker {n})", name, "user", 1.0, True)
        for n, name in ((1, "Marcus Webb"), (2, "Lia"), (3, "Lia"))
    )
    summary = StructuredSummary("S", "en", "x", (), (), (ActionItem(owner, "Test", None, E),))
    chunk = chunk_meeting("m1", meeting, [], summary=summary, names=names)[-1]
    assert chunk.speakers == (expected,)
    assert chunk.text == f"{expected.name or expected.label}: Test"


@pytest.mark.parametrize(
    ("attendees", "owner", "expected"),
    [
        # Ana Lima's voice has no name yet, but she attends: "Ana" can be either.
        (("Ana Souza", "Ana Lima"), "Ana", ChunkSpeaker(None, "Ana")),
        (("Ana Souza", "Ana Lima"), "Ana Lima", ChunkSpeaker(None, "Ana Lima")),
        (("Ana Souza", "Bo"), "Ana Lima", ChunkSpeaker(None, "Ana Lima")),
        (("Ana Souza", "Bo"), "Ana and Bo", ChunkSpeaker(None, "Ana and Bo")),
        (("Ana Souza", "Bo Berg"), "Bo", ChunkSpeaker(None, "Bo Berg")),
        # The user's own name is another attendee's first name, or the same name.
        (("Gabriel", "Gabriel Costa"), "Gabriel", ChunkSpeaker(None, "Gabriel")),
        (("Ana", "Ana"), "Ana", ChunkSpeaker(None, "Ana")),
        # The same person, typed another way in the attendee list, is not a second one.
        (("Ana", "marcus webb"), "Marcus Webb", ChunkSpeaker("Them (Speaker 1)", "Marcus Webb")),
        (("Ana", " "), "?", ChunkSpeaker(None, "?")),
        # Marcus Lee is only a guess for Speaker 2, enough to doubt a bare "Marcus".
        ((), "Marcus", ChunkSpeaker(None, "Marcus")),
        ((), "Marcus Lee", ChunkSpeaker(None, "Marcus Lee")),
    ],
)
def test_a_task_is_never_given_to_someone_with_a_similar_name(
    attendees: tuple[str, ...], owner: str, expected: ChunkSpeaker
) -> None:
    names = (
        SpeakerName("Them (Speaker 1)", "Marcus Webb", "user", 1.0, True),
        SpeakerName("Them (Speaker 2)", "Marcus Lee", "inferred", 0.6, False),
    )
    summary = StructuredSummary("S", "en", "x", (), (), (ActionItem(owner, "Test", None, E),))
    meeting = replace(MEETING, attendees=attendees)
    chunk = chunk_meeting("m1", meeting, [], summary=summary, names=names)[-1]
    assert chunk.speakers == (expected,)
    assert chunk.text == f"{expected.name}: Test"


def test_a_hidden_guess_never_takes_a_task_from_the_confirmed_person() -> None:
    names = (
        SpeakerName("Them (Speaker 1)", "Lucas", "inferred", 0.3, False),
        SpeakerName("Them (Speaker 2)", "Lucas", "user", 1.0, True),
    )
    summary = StructuredSummary(
        "S",
        "en",
        "x",
        (),
        (),
        (ActionItem("Lucas", "Test", None, E),),
        speakers=(SpeakerIdentity("Them (Speaker 1)", "Lucas", None, E, "low"),),
    )
    chunk = chunk_meeting("m1", MEETING, [], summary=summary, names=names)[-1]
    assert chunk.speakers == (ChunkSpeaker(None, "Lucas"),)


@pytest.mark.parametrize(
    ("attendees", "shown"),
    [
        # The summary's "Ana" was Speaker 1, now Bia; the user is another Ana.
        (("Ana Souza",), {1: "Bia"}),
        # The user swapped two names the summary had the wrong way round.
        ((), {1: "Marcus", 2: "Ana"}),
    ],
)
def test_a_renamed_voice_does_not_pass_its_task_to_a_namesake(
    attendees: tuple[str, ...], shown: dict[int, str]
) -> None:
    names = tuple(
        SpeakerName(f"Them (Speaker {n})", name, "user", 1.0, True) for n, name in shown.items()
    )
    summary = StructuredSummary(
        "S",
        "en",
        "x",
        (),
        (),
        (ActionItem("Ana", "Test", None, E),),
        speakers=(SpeakerIdentity("Them (Speaker 1)", "Ana", None, E),),
    )
    meeting = replace(MEETING, attendees=attendees)
    chunk = chunk_meeting("m1", meeting, [], summary=summary, names=names)[-1]
    assert chunk.speakers == (ChunkSpeaker(None, "Ana"),)


def test_the_second_attendee_is_never_the_user() -> None:
    for first, said in (("🙂", "🙂: Hi."), (" ", "You: Hi."), ("Me", "You: Hi.")):
        meeting = replace(MEETING, attendees=(first, "Bo"))
        assert chunk_meeting("m1", meeting, turns("Hi."))[0].text == said


def test_a_blank_owner_or_task() -> None:
    items = (ActionItem(" ", "Test", None, E), ActionItem("Me", " ", None, E))
    summary = StructuredSummary("S", "en", " ", (), (), items)
    (chunk,) = chunk_meeting("m1", MEETING, [], summary=summary)
    assert (chunk.text, chunk.speakers) == ("Test", ())


def test_an_owner_follows_the_name_the_user_gave_the_voice() -> None:
    summary = StructuredSummary(
        "S",
        "en",
        "x",
        (),
        (),
        (ActionItem("Lucas", "Test", None, E), ActionItem("Rita", "Ship", None, E)),
        speakers=(
            SpeakerIdentity("Them (Speaker 1)", "Lucas", None, E),
            SpeakerIdentity("Them (Speaker 2)", "Rita", None, E),
        ),
    )
    names = (SpeakerName("Them (Speaker 1)", "Marcus Webb", "user", 1.0, True),)
    chunks = chunk_meeting("m1", MEETING, [], summary=summary, names=names)[-2:]
    assert [c.text for c in chunks] == ["Marcus Webb: Test", "Rita: Ship"]
    assert [c.speakers[0].label for c in chunks] == ["Them (Speaker 1)", None]


def test_a_legacy_transcript_reads_me_as_you() -> None:
    text = (
        "# Transcript — Old\n\nStarted: 2026-10-01T14:00:00Z\n\n"
        "**[00:00:01] Me:** Hi.\n\n**[00:00:04] Them:** Hello.\n"
    )
    title, started_at, legacy = decode_transcript(text)
    (chunk,) = chunk_meeting("old", Meeting(title, started_at, "auto"), legacy)
    assert chunk.text == "You: Hi.\nThem: Hello."
    assert chunk.speakers[0] == ChunkSpeaker("You", None)
    assert (chunk.start_ms, chunk.end_ms) == (1_000, 4_000)


def test_a_size_below_one_token_is_refused() -> None:
    with pytest.raises(ValueError, match="max_tokens"):
        chunk_meeting("m1", MEETING, turns("Hi."), max_tokens=0)


def _summary_of(script: MeetingScript, said: list[Turn]) -> StructuredSummary:
    """The script's ground truth as a perfect summary would hold it."""
    at = {t.id: turn.start_ms for t, turn in zip(script.turns, said, strict=True)}
    names = {p.id: p.name for p in script.participants}
    return StructuredSummary(
        title=script.title,
        language=script.language,
        tldr=script.topic,
        highlights=tuple(Highlight(n.text, n.text, n.text, None) for n in script.notes),
        other_topics=tuple(Topic(d.text, Evidence(at[d.turn], d.quote)) for d in script.decisions),
        action_items=tuple(
            ActionItem(names[a.owner], a.task, None, Evidence(at[a.turn], a.quote))
            for a in script.action_items
        ),
    )


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.parent.name)
@pytest.mark.parametrize("max_tokens", [MAX_CHUNK_TOKENS, 20])
def test_nothing_of_a_fixture_is_lost(path: Path, max_tokens: int) -> None:
    script = decode_script(path.read_text(encoding="utf-8"))
    transcript_md, notes_md = ideal_files(script)
    title, started_at, said = decode_transcript(transcript_md)
    notes = decode_notes(notes_md)[1]
    summary = _summary_of(script, said)
    meeting = Meeting(title, started_at, script.language, attendees=attendees_of(script))
    chunks = chunk_meeting(script.id, meeting, said, notes, summary, max_tokens=max_tokens)

    speech = of_kind(chunks, ChunkKind.SPEECH)
    # Sizes are measured with the labels, so names, which only make lines longer or
    # shorter, cut the speech at the same places.
    plain = chunk_meeting(script.id, replace(meeting, attendees=()), said, max_tokens=max_tokens)
    assert all(len(c.text) <= max_tokens * CHARS_PER_TOKEN for c in plain)
    assert [(c.start_ms, c.end_ms) for c in plain] == [(c.start_ms, c.end_ms) for c in speech]
    # Every turn's words, in order and once: only the "Name: " prefixes are added.
    spoken = [line.split(": ", 1)[1].split() for c in speech for line in c.text.splitlines()]
    assert [w for words in spoken for w in words] == [w for t in said for w in t.text.split()]
    for turn in said:
        assert any(c.start_ms <= turn.start_ms <= c.end_ms for c in speech)  # type: ignore[operator]
    if max_tokens == MAX_CHUNK_TOKENS:  # no fixture has a turn this long, so none is cut
        lines = [line.split(": ", 1)[1] for c in speech for line in c.text.splitlines()]
        assert lines == [t.text for t in said]

    assert [c.text for c in of_kind(chunks, ChunkKind.NOTE)] == [n.text for n in notes]
    assert [c.text for c in of_kind(chunks, ChunkKind.SUMMARY)] == [
        script.topic,
        *(f"{n.text}\n{n.text}" for n in script.notes),
        *(d.text for d in script.decisions),
    ]
    actions = of_kind(chunks, ChunkKind.ACTION_ITEM)
    assert [c.text.split(": ", 1)[1] for c in actions] == [a.task for a in script.action_items]
    people = {p.id: p.name for p in script.participants}
    assert [c.speakers[0].name for c in actions] == [people[a.owner] for a in script.action_items]
    assert all(c.meeting_id == script.id and c.title == title for c in chunks)
    assert all(c.started_at == started_at for c in chunks)

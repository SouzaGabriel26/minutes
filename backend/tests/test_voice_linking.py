"""Clustering local speakers into voices, and the per-chunk cache codec."""

from minutes.domain.voices import ChunkVoices, LocalTurn
from minutes.formats.speaker_cache_json import decode_speaker_cache, encode_speaker_cache
from minutes.formats.speech_json import decode_diarization, decode_embedding
from minutes.voices.linking import LocalSpeaker, link_voices, normalized


def unit(*xs: float) -> tuple[float, ...]:
    return tuple(normalized(xs))


def test_close_voices_in_different_files_merge() -> None:
    items = [
        LocalSpeaker("a", unit(1, 0.1), 10),
        LocalSpeaker("a", unit(0, 1), 10),
        LocalSpeaker("b", unit(1, 0.2), 10),
        LocalSpeaker("b", unit(0.1, 1), 10),
    ]
    assert link_voices(items) == [0, 1, 0, 1]


def test_two_speakers_of_one_file_never_merge() -> None:
    items = [LocalSpeaker("a", unit(1, 0), 10), LocalSpeaker("a", unit(1, 0.01), 10)]
    assert link_voices(items) == [0, 1]


def test_distant_voices_stay_apart() -> None:
    items = [LocalSpeaker("a", unit(1, 0), 10), LocalSpeaker("b", unit(1, 1.1), 10)]
    assert link_voices(items) == [0, 1]  # cosine about 0.67, under SAME_VOICE


def test_known_attendees_cap_the_voices_below_same_voice() -> None:
    # Two distant voices in different files: apart by default, one voice when
    # only one person can be on the other side.
    items = [LocalSpeaker("a", unit(1, 0), 10), LocalSpeaker("b", unit(1, 1.1), 10)]
    assert link_voices(items, max_voices=1) == [0, 0]
    assert link_voices(items, max_voices=2) == [0, 1]


def test_the_cap_merges_the_closest_voices_first() -> None:
    items = [
        LocalSpeaker("a", unit(1, 0, 0), 10),
        LocalSpeaker("b", unit(0, 1, 0), 10),
        LocalSpeaker("c", unit(1, 0.5, 1), 10),  # nearer to "a" (0.67) than to "b" (0.33)
    ]
    assert link_voices(items) == [0, 1, 2]
    assert link_voices(items, max_voices=2) == [0, 1, 0]


def test_the_cap_merges_one_file_s_speakers_only_as_a_last_resort() -> None:
    # The diarizer split one person inside file "a"; only one remote attendee.
    items = [
        LocalSpeaker("a", unit(1, 0), 10),
        LocalSpeaker("a", unit(1, 0.5), 10),
        LocalSpeaker("b", unit(1, 0.4), 10),
    ]
    assert link_voices(items, max_voices=1) == [0, 0, 0]
    # With room for two, the same-file rule still holds.
    assert link_voices(items, max_voices=2) == [0, 1, 1]


def test_different_people_stay_apart_when_the_list_misses_one() -> None:
    # Three people, two of them on the list: the third joined after it was written.
    items = [
        LocalSpeaker("a", unit(1, 0, 0), 60),
        LocalSpeaker("a", unit(0, 1, 0), 60),
        LocalSpeaker("b", unit(1, 0.1, 0), 60),
        LocalSpeaker("b", unit(0, 1, 0.1), 60),
        LocalSpeaker("b", unit(0.1, 0, 1), 60),
    ]
    log: list[str] = []
    assert link_voices(items, 2, log.append) == [0, 1, 0, 1, 2]
    assert log == ["Kept 3 voices for 2 remote attendees: they sound like different people"]


def test_a_split_voice_is_joined_even_when_the_list_misses_one() -> None:
    items = [
        LocalSpeaker("a", unit(1, 0, 0), 60),
        LocalSpeaker("a", unit(1, 0.8, 0), 30),  # a piece of the first (0.78)
        LocalSpeaker("a", unit(0, 0, 1), 60),
    ]
    log: list[str] = []
    assert link_voices(items, 1, log.append) == [0, 0, 1]
    assert log[0] == "More voices than attendees: merged two, in one file (similarity 0.78)"


def test_a_laugh_does_not_join_two_people() -> None:
    items = [
        LocalSpeaker("a", unit(1, 0, 0), 60),
        LocalSpeaker("a", unit(1, 1.7, 0), 60),  # alike (0.51), but as many as listed
        LocalSpeaker("a", unit(0, 0, 1), 5),
    ]
    voices = link_voices(items, max_voices=2)
    assert voices[0] != voices[1]
    assert len(set(voices)) == 2


def test_one_remote_attendee_can_still_have_two_voices() -> None:
    # Somebody else came to a one-to-one: the list is no proof against 20 s of speech.
    items = [LocalSpeaker("a", unit(1, 0), 60), LocalSpeaker("a", unit(0, 1), 60)]
    assert link_voices(items, max_voices=1) == [0, 1]


def test_a_brief_sound_is_no_extra_voice() -> None:
    items = [LocalSpeaker("a", unit(1, 0), 60), LocalSpeaker("a", unit(0, 1), 5)]
    assert link_voices(items, max_voices=1) == [0, 0]
    assert link_voices(items) == [0, 1]


def test_fewer_voices_than_attendees_are_left_alone() -> None:
    items = [LocalSpeaker("a", unit(1, 0), 10), LocalSpeaker("b", unit(0, 1), 10)]
    assert link_voices(items, max_voices=4) == [0, 1]


def test_a_speaker_without_embedding_takes_the_only_free_voice_or_none() -> None:
    items = [
        LocalSpeaker("a", unit(1, 0), 10),
        LocalSpeaker("b", unit(0, 1), 10),
        LocalSpeaker("b", None, 1),  # voice 1 is in its file: voice 0 is the only one free
        LocalSpeaker("c", None, 1),  # both voices free: unknown
    ]
    assert link_voices(items) == [0, 1, 0, None]


def test_the_cache_round_trips_in_diarize_py_form() -> None:
    text = (
        '{"turns": [{"start": 0.5, "end": 3.25, "speaker": 0}, '
        '{"start": 4.0, "end": 9.0, "speaker": "SPEAKER_1"}], '
        '"embeddings": {"0": [0.6, 0.8]}, "seconds": {"0": 2.75, "SPEAKER_1": 5.0}}'
    )
    voices = decode_speaker_cache(text)
    assert voices == ChunkVoices(
        (LocalTurn(0.5, 3.25, 0), LocalTurn(4.0, 9.0, "SPEAKER_1")),
        {"0": (0.6, 0.8)},
        {"0": 2.75, "SPEAKER_1": 5.0},
    )
    assert encode_speaker_cache(voices) == text


def test_speech_output_is_read_after_its_progress_lines() -> None:
    output = 'Loading...\n{"segments": [{"start": 1, "end": 2.5, "speaker": 3, "x": 1}]}'
    assert decode_diarization(output) == [LocalTurn(1, 2.5, 3)]
    assert decode_embedding('{"embedding": [1, 2]}') == [1, 2]


def test_with_too_many_voices_a_file_of_its_own_needs_less_likeness() -> None:
    # 0.64 alike: noise between two files, but two people when the diarizer heard both.
    first, second = unit(1, 0, 0), unit(1, 1.2, 0)
    apart = [LocalSpeaker("a", first, 60), LocalSpeaker("b", second, 60)]
    assert link_voices(apart, 1) == [0, 0]
    together = [LocalSpeaker("a", first, 60), LocalSpeaker("a", second, 60)]
    assert link_voices(together, 1) == [0, 1]


def test_a_split_voice_is_joined_before_somebody_who_spoke_little() -> None:
    items = [
        LocalSpeaker("a", unit(1, 0, 0), 60),
        LocalSpeaker("a", unit(1, 0.75, 0), 30),  # a piece of the first (0.80)
        LocalSpeaker("a", unit(0, 0, 1), 60),
        LocalSpeaker("a", unit(0, 1, 0.05), 15),  # on the list too
    ]
    assert link_voices(items, 3) == [0, 0, 1, 2]

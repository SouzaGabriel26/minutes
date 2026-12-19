from minutes.transcription.clips import (
    JOIN_GAP_MS,
    MAX_CLIP_MS,
    PAD_MS,
    Clip,
    fixed_clips,
    group_into_clips,
    language_sample,
    parse_detected_language,
    parse_speech_regions,
)


def test_vad_output_is_read_as_centiseconds() -> None:
    output = (
        "whisper_vad_init: loading model\n"
        "Speech segment 0: start = 1.50, end = 320.04\n"
        "Speech segment 1: start = 400.00, end = 512.30\n"
    )
    assert parse_speech_regions(output) == [(15, 3200), (4000, 5123)]


def test_no_speech_gives_no_regions() -> None:
    assert parse_speech_regions("no speech detected\n") == []
    assert group_into_clips([], 10_000) == []


def test_close_regions_join_and_far_ones_split() -> None:
    regions = [(1_000, 2_000), (2_000 + JOIN_GAP_MS, 9_000), (9_000 + JOIN_GAP_MS + 1, 16_000)]
    assert group_into_clips(regions, 60_000) == [
        Clip(1_000 - PAD_MS, 9_000 + PAD_MS),
        Clip(9_000 + JOIN_GAP_MS + 1 - PAD_MS, 16_000 + PAD_MS),
    ]


def test_a_clip_never_grows_past_the_whisper_window() -> None:
    regions = [(0, 20_000), (21_000, MAX_CLIP_MS), (MAX_CLIP_MS + 1_000, MAX_CLIP_MS + 2_000)]
    clips = group_into_clips(regions, 120_000)
    assert [(c.start_ms, c.end_ms) for c in clips] == [
        (0, MAX_CLIP_MS + PAD_MS),
        (MAX_CLIP_MS + 1_000 - PAD_MS, MAX_CLIP_MS + 2_000 + PAD_MS),
    ]


def test_padding_stays_inside_the_file() -> None:
    assert group_into_clips([(50, 9_950)], 10_000) == [Clip(0, 10_000)]


def test_language_sample_takes_the_longest_clips_until_30_s() -> None:
    clips = [Clip(0, 5_000), Clip(0, 20_000), Clip(0, 8_000), Clip(0, 8_000), Clip(0, 25_000)]
    assert language_sample(clips) == [4, 1]
    assert language_sample(clips[:4]) == [1, 2, 3]  # ties keep their order
    assert language_sample([Clip(0, 1_000)]) == [0]  # less than 30 s: everything


def test_detected_language_or_auto() -> None:
    assert parse_detected_language("whisper_full: auto-detected language: pt (p = 0.97)") == "pt"
    assert parse_detected_language("error: failed to read audio") == "auto"


def test_without_vad_the_whole_file_is_cut_into_whisper_windows() -> None:
    assert fixed_clips(2 * MAX_CLIP_MS + 4_000) == [
        Clip(0, MAX_CLIP_MS),
        Clip(MAX_CLIP_MS, 2 * MAX_CLIP_MS),
        Clip(2 * MAX_CLIP_MS, 2 * MAX_CLIP_MS + 4_000),
    ]
    assert fixed_clips(0) == []

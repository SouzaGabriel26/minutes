import time

import pytest

from minutes.rag.citations import CitationFilter, without_citations


def run(text: str, size: int = 1, known: range = range(1, 10)) -> tuple[str, CitationFilter]:
    checked = CitationFilter(known)
    pieces = [checked.feed(text[i : i + size]) for i in range(0, len(text), size)]
    return "".join([*pieces, checked.finish()]), checked


@pytest.mark.parametrize("size", [1, 2, 3, 7, 1000])
@pytest.mark.parametrize(
    ("text", "shown", "cited", "dropped"),
    [
        ("On Friday [7]. Then [3][7].", "On Friday [1]. Then [2][1].", [7, 3], []),
        ("On Friday [42].", "On Friday.", [], [42]),
        ("On Friday [42] [2] or so", "On Friday [1] or so", [2], [42]),
        ("Both [2, 5; 42].", "Both [1][2].", [2, 5], [42]),
        ("All [2-4].", "All [1][2][3].", [2, 3, 4], []),
        ("Both [2 e 42] and [5 and 2].", "Both [1] and [2][1].", [2, 5], [42]),
        ("It [#42], [source 3], [fontes 3, 42].", "It, [1], [1].", [3], [42, 42]),
        ("It [3, p. 42] or [3,\n42].", "It [1] or [1].", [3], [42]),
        ("Cut [3, 42", "Cut [1]", [3], [42]),
        ("Cut [42", "Cut", [], [42]),
        (
            f"All [{', '.join(map(str, range(1, 41)))}].",
            f"All {''.join(f'[{n}]' for n in range(1, 10))}.",
            list(range(1, 10)),
            list(range(10, 41)),
        ),
        ("At [00:01:02] [5].", "At [00:01:02] [1].", [5], []),
        ("At [10:30], in [2026], v[1.5]", "At [10:30], in [2026], v[1.5]", [], []),
        ("At [3, 00:02:29] or [00:02:29, 42].", "At [1] or.", [3], [42]),
        ("It [passage 42], [reunião 3], [^3].", "It, [1], [1].", [3], [42]),
        ("- [2026-10-15] Sync [2]", "- [2026-10-15] Sync [1]", [2], []),
        (
            "[2026-10-15 14:00] [15-10] [15/10/2026] a[0]",
            "[2026-10-15 14:00] [15-10] [15/10/2026] a[0]",
            [],
            [],
        ),
        ("It [3: 00:02:29], [42/3], [3 ou 42].", "It [1], [1], [1].", [3], [42, 42]),
        ("[2nd try] [e] [v1]", "[2nd try] [e] [v1]", [], []),
        ("- [ ] write [sic] a[i", "- [ ] write [sic] a[i", [], []),
        ("a [b\nc [1] d", "a [b\nc [1] d", [1], []),
        ("[[4]]", "[[1]]", [4], []),
        ("two  spaces\n\n  and lines ", "two  spaces\n\n  and lines", [], []),
    ],
)
def test_only_known_numbers_are_shown_and_counted_from_one(
    text: str, shown: str, cited: list[int], dropped: list[int], size: int
) -> None:
    result, checked = run(text, size)
    assert result == shown
    assert checked.cited == cited
    assert checked.dropped == dropped


def test_a_mark_is_not_text() -> None:
    shown, checked = run("[not_found]\n\nNobody said it [2].")
    assert shown == "Nobody said it [1]."
    assert checked.marks == {"not_found"}


def test_text_does_not_wait_longer_than_it_has_to() -> None:
    checked = CitationFilter({1})
    assert checked.feed("Friday") == "Friday"
    assert checked.feed(" [1") == ""
    assert checked.feed("] and") == " [1] and"
    assert checked.feed(" [" + "x" * 61) == " [" + "x" * 61


def test_an_earlier_answer_loses_its_numbers() -> None:
    assert without_citations("Friday [1][2], or [3, 4] at [00:01:02]") == (
        "Friday, or at [00:01:02]"
    )


def test_a_long_run_of_digits_takes_no_time() -> None:
    # A pattern that tried every way to split it would never end.
    shown, _ = run("[" + "1" * 500 + "x]", 50)
    assert shown.endswith("1x]")


def test_a_long_list_of_timestamps_takes_no_time() -> None:
    # Each one can be read as a time or as numbers: trying every reading would never end.
    for inside in (":".join(["11"] * 60) + "x", ", ".join(["11:11:11"] * 60) + "x"):
        start = time.monotonic()
        shown, checked = run(f"[{inside}]", 1000)
        assert shown == f"[{inside}]"
        assert not checked.cited and not checked.dropped
        assert time.monotonic() - start < 1

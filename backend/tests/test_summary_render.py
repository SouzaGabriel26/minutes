"""summary.md rendered from the structured summary."""

from minutes.domain.summary import ActionItem, Evidence, Highlight, StructuredSummary, Topic
from minutes.summary.render import render_markdown

E = Evidence(1_000, "quote")


def test_renders_every_section_in_order() -> None:
    summary = StructuredSummary(
        title="Sync",
        language="en",
        tldr="Ships Friday.",
        highlights=(Highlight("ship", "Ship date", "Friday, tests by Thursday.", E),),
        other_topics=(Topic("Hiring is paused.", E), Topic("Office move in May.", E)),
        action_items=(
            ActionItem("Ana", "Finish the tests", "Thursday", E),
            ActionItem("Me", "Book a room", None, E),
        ),
    )
    assert render_markdown(summary) == (
        "# Sync\n\n"
        "## TL;DR\nShips Friday.\n\n"
        "## My highlights\n\n"
        "### Ship date\nFriday, tests by Thursday.\n\n"
        "## Other topics discussed\n- Hiring is paused.\n- Office move in May.\n\n"
        "## Action items\n- [ ] Ana — Finish the tests (Thursday)\n- [ ] Me — Book a room\n"
    )


def test_headings_follow_the_language_and_empty_sections_are_left_out() -> None:
    summary = StructuredSummary("Reunião", "pt", "Lança sexta.", (), (), ())
    assert render_markdown(summary) == "# Reunião\n\n## TL;DR\nLança sexta.\n"
    pt = StructuredSummary("R", "pt", "x", (), (), (ActionItem("Ana", "Testar", None, E),))
    assert "## Itens de ação\n- [ ] Ana — Testar\n" in render_markdown(pt)


def test_unknown_language_gets_english_headings() -> None:
    summary = StructuredSummary("R", "de", "x", (), (Topic("Budget", E),), ())
    assert "## Other topics discussed\n- Budget\n" in render_markdown(summary)


def test_line_breaks_cannot_break_headings_or_bullets() -> None:
    summary = StructuredSummary(
        "Sync\n# not a title",
        "en",
        "x",
        (),
        (Topic("one\n- two", E),),
        (ActionItem("Ana\n", "test\nit", " ", E),),
    )
    md = render_markdown(summary)
    assert md.startswith("# Sync # not a title\n")
    assert "- one - two\n" in md
    assert md.endswith("- [ ] Ana — test it\n")

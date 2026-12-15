"""summary.md rendered from the structured summary, in the structure the free-form
prompt asked for (title, TL;DR, highlights, other topics, action items), so the app
and the summary eval read it as before.

Headings follow the meeting's language; an unknown language gets English ones.
"""

from minutes.domain.summary import ActionItem, SpeakerIdentity, StructuredSummary

# (TL;DR, highlights, other topics, action items) per ISO 639-1 code.
HEADINGS: dict[str, tuple[str, str, str, str]] = {
    "en": ("TL;DR", "My highlights", "Other topics discussed", "Action items"),
    "pt": ("TL;DR", "Meus destaques", "Outros tópicos discutidos", "Itens de ação"),
    "es": ("TL;DR", "Mis puntos destacados", "Otros temas tratados", "Tareas pendientes"),
}


def render_markdown(summary: StructuredSummary) -> str:
    """Sections with nothing in them are left out, as the prompt allowed for action items.
    Line breaks inside a heading or a bullet are folded into spaces, so an LLM answer
    cannot break the Markdown structure; the TL;DR and highlight texts keep theirs."""
    tldr, highlights, topics, actions = HEADINGS.get(summary.language, HEADINGS["en"])
    parts = [f"# {_line(summary.title)}", f"## {tldr}\n{summary.tldr.strip()}"]
    if summary.highlights:
        parts.append(f"## {highlights}")
        parts += [f"### {_line(h.heading)}\n{h.text.strip()}" for h in summary.highlights]
    if summary.other_topics:
        bullets = "\n".join(f"- {_line(t.text)}" for t in summary.other_topics)
        parts.append(f"## {topics}\n{bullets}")
    if summary.action_items:
        by_label = {p.label: p for p in summary.speakers}
        bullets = "\n".join(_action(a, by_label) for a in summary.action_items)
        parts.append(f"## {actions}\n{bullets}")
    return "\n\n".join(parts) + "\n"


def _line(text: str) -> str:
    return " ".join(text.split())


def owner_text(owner: str, speakers: dict[str, SpeakerIdentity]) -> str:
    """A transcript label becomes the name the summary found for it, or keeps the label
    with the speaker's role ("Them (Speaker 2, design)"), so a reader can tell who it is."""
    speaker = speakers.get(owner)
    if speaker is None:
        return owner
    if speaker.name and speaker.name.strip():
        return _line(speaker.name)
    if speaker.role and speaker.role.strip():
        role = _line(speaker.role)
        return f"{owner[:-1]}, {role})" if owner.endswith(")") else f"{owner} ({role})"
    return owner


def _action(a: ActionItem, speakers: dict[str, SpeakerIdentity]) -> str:
    due = f" ({_line(a.due)})" if a.due and a.due.strip() else ""
    return f"- [ ] {owner_text(_line(a.owner), speakers)} — {_line(a.task)}{due}"

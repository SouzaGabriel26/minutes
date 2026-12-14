"""summary.md rendered from the structured summary, in the structure the free-form
prompt asked for (title, TL;DR, highlights, other topics, action items), so the app
and the summary eval read it as before.

Headings follow the meeting's language; an unknown language gets English ones.
"""

from minutes.domain.summary import ActionItem, StructuredSummary

# (TL;DR, highlights, other topics, action items) per ISO 639-1 code.
HEADINGS: dict[str, tuple[str, str, str, str]] = {
    "en": ("TL;DR", "My highlights", "Other topics discussed", "Action items"),
    "pt": ("TL;DR", "Meus destaques", "Outros tópicos discutidos", "Itens de ação"),
    "es": ("TL;DR", "Mis puntos destacados", "Otros temas tratados", "Tareas pendientes"),
}


def render_markdown(summary: StructuredSummary) -> str:
    """Sections with nothing in them are left out, as the prompt allowed for action items."""
    tldr, highlights, topics, actions = HEADINGS.get(summary.language, HEADINGS["en"])
    parts = [f"# {summary.title}", f"## {tldr}\n{summary.tldr}"]
    if summary.highlights:
        parts.append(f"## {highlights}")
        parts += [f"### {h.heading}\n{h.text}" for h in summary.highlights]
    if summary.other_topics:
        parts.append(f"## {topics}\n" + "\n".join(f"- {t.text}" for t in summary.other_topics))
    if summary.action_items:
        parts.append(f"## {actions}\n" + "\n".join(_action(a) for a in summary.action_items))
    return "\n\n".join(parts) + "\n"


def _action(a: ActionItem) -> str:
    due = f" ({a.due})" if a.due else ""
    return f"- [ ] {a.owner} — {a.task}{due}"

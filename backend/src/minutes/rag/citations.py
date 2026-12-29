"""Checks an answer's citations while it streams.

The model cites what the tools returned by number, as `[3]`. A number no tool gave is
taken out before anyone sees it, and the others are counted again from 1 in the order
they appear, so the text and its list of sources always agree.

Two marks go the same way: `[not_found]` and `[off_topic]` say what kind of answer this
is, for the app to act on, and are not text.
"""

import re
from collections.abc import Container, Mapping

from minutes.domain.chat import Outcome

NOT_FOUND = "not_found"
OFF_TOPIC = "off_topic"
MARKS = frozenset({NOT_FOUND, OFF_TOPIC})

# How much of an open bracket waits to be a mark or a citation: past it, it is only text.
MAX_BRACKET = 60
# A list of numbers waits for longer, since it could cite every meeting of a month.
MAX_NUMBERS = 600
# The prompt asks for [3][5], but a model also writes [3, 5], [3-5], [3 e 5], [#3],
# [source 3, p. 2] or [3, 00:02:29], and those are checked too. The shape is strict, so that
# a date, a time, a year or a[0] stays text and is never taken for a source.
_NUMBER = r"[1-9]\d{0,2}(?!\d)"
_TIME = r"\d{1,2}:\d{2}(?::\d{2})?(?!\d)"
_PAGE = r"(?:pp?\.?|page|página)\s*\d+"
_WORD = (
    r"(?:[#^]|(?:ref|sources?|fontes?|passages?|trechos?|meetings?|reuni(?:ão|ões)|notes?"
    r"|notas?|summary|resumo)\s+)"
)
# Atomic (`?>`): "11:11:11" is a time or numbers around colons, and trying every split of a long
# list of them would never end.
_ITEM = rf"(?>{_TIME}|{_PAGE}|{_WORD}?{_NUMBER}(?:\s*[-–]\s*{_NUMBER})?)"
_BETWEEN = r"(?:\s*[,;:&/]\s*|\s+(?:e|and|y|ou|or|at)\s+)"
_CITATION = re.compile(rf"\s*{_ITEM}(?:{_BETWEEN}{_ITEM})*\s*", re.I)
_RANGE = re.compile(rf"({_NUMBER})(?:\s*[-–]\s*({_NUMBER}))?")
_MAX_RANGE = 50


class CitationFilter:
    def __init__(self, known: Container[int]) -> None:
        self._known = known
        self._waiting = ""  # may still become a citation
        self._started = False
        self.cited: list[int] = []  # the tools' numbers; the place here is the number shown
        self.dropped: list[int] = []
        self.marks: set[str] = set()

    def feed(self, text: str) -> str:
        """The part of the text so far that is ready to show."""
        self._waiting += text
        out: list[str] = []
        while self._waiting:
            # Blanks before a bracket wait with it: they go away with a dropped citation.
            found = re.search(r"[ \t]*(?:\[|\Z)", self._waiting)
            assert found is not None  # \Z always matches
            out.append(self._waiting[: found.start()])
            self._waiting = self._waiting[found.start() :]
            if "[" not in found.group():
                break
            opened = self._waiting.index("[") + 1
            inside, closed, _ = self._waiting[opened:].partition("]")
            if closed and _is_whole(inside):
                out.append(self._checked(self._waiting[: opened - 1], inside))
                self._waiting = self._waiting[opened + len(inside) + 1 :]
                continue
            if not closed and _can_wait(inside):
                break
            inside = self._waiting[opened:]
            out.append(self._waiting[:opened])
            self._waiting = inside
        return self._shown("".join(out))

    @property
    def outcome(self) -> Outcome:
        if OFF_TOPIC in self.marks:
            return Outcome.REFUSED
        return Outcome.NOT_FOUND if NOT_FOUND in self.marks else Outcome.ANSWERED

    def finish(self) -> str:
        """What was still waiting when the answer ended."""
        rest, self._waiting = self._waiting, ""
        blanks, opened, inside = rest.partition("[")
        inside = inside.rstrip(" ,;")
        if opened and _cited(inside):  # the end cut a citation in two
            rest = self._checked(blanks, inside)
        return self._shown(rest.rstrip())

    def _shown(self, text: str) -> str:
        if not self._started:
            text = text.lstrip()  # what a mark at the start leaves behind
            self._started = bool(text)
        return text

    def _checked(self, blanks: str, inside: str) -> str:
        mark = inside.strip().lower()
        if mark in MARKS:
            self.marks.add(mark)
            return ""
        numbers = _cited(inside)
        if not numbers:
            return f"{blanks}[{inside}]"
        shown = []
        for number in numbers:
            if number not in self._known:
                self.dropped.append(number)
                continue
            if number not in self.cited:
                self.cited.append(number)
            shown.append(f"[{self.cited.index(number) + 1}]")
        return blanks + "".join(shown) if shown else ""


def without_citations(text: str) -> str:
    """An earlier answer for the model to read: its numbers mean nothing now, and would
    be taken for this question's."""
    return replace_citations(text, {})


def replace_citations(text: str, shown: Mapping[int, str]) -> str:
    """Each cited number as `shown` has it. One that is not there is taken out."""

    def replaced(found: re.Match[str]) -> str:
        numbers = _cited(found[2])
        if not numbers:
            return found[0]
        new = "".join(shown.get(n, "") for n in numbers)
        return found[1] + new if new else ""

    return re.sub(r"([ \t]*)\[([^\[\]]*)\]", replaced, text)


def _is_whole(inside: str) -> bool:
    if _cited(inside):
        return True
    return len(inside) <= MAX_BRACKET and not re.search(r"[\[\n]", inside)


def _can_wait(inside: str) -> bool:
    if len(inside) <= MAX_NUMBERS and re.fullmatch(r"[\d\s,;&–-]*", inside):
        return True
    return len(inside) <= MAX_BRACKET and not re.search(r"[\[\n]", inside)


def _cited(inside: str) -> list[int]:
    """The numbers a bracket cites; none when it is text."""
    if not _CITATION.fullmatch(inside):
        return []
    found: list[int] = []
    for start, end in _RANGE.findall(re.sub(rf"{_TIME}|{_PAGE}", "", inside, flags=re.I)):
        first, last = int(start), int(end or start)
        if last < first:
            return []  # a day and a month, or a score
        found += range(first, last + 1) if last - first < _MAX_RANGE else (first, last)
    return list(dict.fromkeys(found))

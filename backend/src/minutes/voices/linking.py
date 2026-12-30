"""Linking each chunk's local speakers into the meeting's voices: centroid-linkage
clustering of their embeddings, as diarize.py does it.

The float arithmetic keeps diarize.py's order of operations, so the same
embeddings give the same clusters, down to borderline similarities."""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

# Cosine similarity above which two files' speakers are merged into one voice.
# Measured: the same person across files 0.84–0.99; different people up to 0.61
# (synthetic voices from one TTS engine) and below 0.1 on a real call.
SAME_VOICE = 0.7
# With more voices than attendees, voices less alike than this stay apart anyway: the
# list is then more likely one person short (somebody joined late) than one person
# split in two. A voice too many can be named; two people in one voice cannot be told
# apart again once the audio is deleted. For voices of different files: noisy audio can
# leave one person's voice under SAME_VOICE there. Two voices of the same file need
# SAME_VOICE itself, as the diarizer, which heard them together, told them apart: the
# pieces of one split voice are 0.72 to 0.82 alike on the fixtures, two people of the
# same engine 0.58 to 0.66. Every merge the list causes is logged.
CAP_FLOOR = 0.6
# Unless one of the two spoke less than this in the whole meeting: a laugh, a
# notification or a shared video is no reason to doubt the list.
EXTRA_VOICE_SECONDS = 20.0


@dataclass(frozen=True, slots=True)
class LocalSpeaker:
    """One speaker of one chunk, as the clustering sees it."""

    file: str  # the chunk it belongs to; two speakers of one file never merge
    embedding: tuple[float, ...] | None  # unit length; None when it spoke too little
    seconds: float  # how long it spoke, the weight of its embedding


def normalized(vector: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


def centroid(members: list[int], items: Sequence[LocalSpeaker]) -> list[float]:
    """Average of the members' embeddings, weighted by how long each one spoke."""
    first = items[members[0]].embedding
    assert first is not None  # only speakers with an embedding are clustered
    total = [0.0] * len(first)
    for i in members:
        embedding = items[i].embedding
        assert embedding is not None
        for k, x in enumerate(embedding):
            total[k] += x * items[i].seconds
    return normalized(total)


def _closest(
    clusters: list[list[int]],
    items: Sequence[LocalSpeaker],
    *,
    same_file: bool,
    at_least: float,
    brief: bool = False,
) -> tuple[tuple[int, int] | None, float]:
    """The two most similar clusters, at least that similar, and their similarity.
    With `same_file` False, clusters that share a file are never paired; with
    `brief`, one of the two must have spoken less than EXTRA_VOICE_SECONDS."""
    centroids = [centroid(c, items) for c in clusters]
    files = [{items[i].file for i in c} for c in clusters]
    short = [sum(items[i].seconds for i in c) < EXTRA_VOICE_SECONDS for c in clusters]
    best, pair = -2.0, None
    for a in range(len(clusters)):
        for b in range(a + 1, len(clusters)):
            if not same_file and files[a] & files[b]:
                continue
            if brief and not (short[a] or short[b]):
                continue
            similarity = cosine(centroids[a], centroids[b])
            if similarity >= at_least and similarity > best:
                best, pair = similarity, (a, b)
    return pair, best


def link_voices(
    items: Sequence[LocalSpeaker],
    max_voices: int | None = None,
    log: Callable[[str], None] = lambda _: None,
) -> list[int | None]:
    """The voice number of each item. Two speakers of the same file stay apart:
    the diarizer already said they are different people.

    `max_voices` is how many people should be on the other side, when the meeting's
    attendees are known. Voice separation's main fault is one person split into
    two voices, so while there are more voices than that, the closest ones are
    merged even below SAME_VOICE, and as a last resort two speakers of the same
    file too (the diarizer split one voice inside a file). It is not a promise:
    voices that sound like different people stay apart (CAP_FLOOR, SAME_VOICE in one
    file), since the list can miss somebody."""
    clusters = [[i] for i, item in enumerate(items) if item.embedding]
    while len(clusters) > 1:
        over = max_voices is not None and len(clusters) > max_voices
        where = "across files"
        floor = CAP_FLOOR if over else SAME_VOICE
        pair, best = _closest(clusters, items, same_file=False, at_least=floor)
        if pair is None and over:
            where = "in one file"
            pair, best = _closest(clusters, items, same_file=True, at_least=SAME_VOICE)
        if pair is None and over:
            # Last, as it joins voices however different they are: somebody who spoke
            # little may be on the list, and the voice too many a split one.
            where = "one of them brief"
            pair, best = _closest(clusters, items, same_file=True, at_least=-2.0, brief=True)
        if pair is None:
            break
        if best < SAME_VOICE or where != "across files":
            log(f"More voices than attendees: merged two, {where} (similarity {best:.2f})")
        a, b = pair
        clusters[a] += clusters.pop(b)
    if max_voices is not None and len(clusters) > max_voices:
        log(
            f"Kept {len(clusters)} voices for {max_voices} remote attendees: "
            "they sound like different people"
        )
    voice: dict[int, int | None] = {}
    for n, members in enumerate(clusters):
        for i in members:
            voice[i] = n
    # A speaker with too little speech for an embedding can only be placed when
    # exactly one voice is not already speaking in the same file. Otherwise it
    # stays unknown (None), and the merge labels its lines plain "Them". This is a
    # guess: a brand-new person's short interjection can take that free number.
    # Checked in item order, so a speaker placed here counts for the next ones.
    for i, item in enumerate(items):
        if i in voice:
            continue
        taken = {
            voice[j] for j, other in enumerate(items) if j in voice and other.file == item.file
        }
        options = [n for n in range(len(clusters)) if n not in taken]
        voice[i] = options[0] if len(options) == 1 else None
    return [voice[i] for i in range(len(items))]

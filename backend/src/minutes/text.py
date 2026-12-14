"""Text matching shared by the quote checks and the evals.

The fixtures' ground truth, the summary's evidence and the WER all compare words
the same way, so a quote that passes one check passes the others.
"""

import re
import unicodedata


def normalize(text: str) -> str:
    """Case, accents, punctuation and spacing do not count when matching a quote,
    so "Fechado, então!" matches "fechado entao". The words must still match."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    letters = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w]+", " ", letters).split())

"""Evidence verification: every quote must exist word for word in the request."""
import re
from dataclasses import dataclass

_QUOTE_CHARS = "\"'“”‘’`"


@dataclass(frozen=True)
class Match:
    start: int
    end: int
    text: str  # the exact span from the original request


def find_evidence(source: str, quote: str) -> Match | None:
    """Return the exact span of `quote` in `source`, or None.

    Case-sensitive and word-for-word. Only whitespace differences (line breaks,
    double spaces) and one pair of wrapping quote marks are tolerated. Quotes
    containing "..." joins are not matched, which is intentional.
    """
    q = quote.strip()
    if len(q) >= 2 and q[0] in _QUOTE_CHARS and q[-1] in _QUOTE_CHARS:
        q = q[1:-1].strip()
    tokens = q.split()
    if not tokens:
        return None
    body = r"\s+".join(re.escape(t) for t in tokens)
    prefix = r"(?<!\w)" if re.match(r"\w", tokens[0][0]) else ""
    suffix = r"(?!\w)" if re.match(r"\w", tokens[-1][-1]) else ""
    m = re.search(prefix + body + suffix, source)
    return Match(m.start(), m.end(), m.group(0)) if m else None

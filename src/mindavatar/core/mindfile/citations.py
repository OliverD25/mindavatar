import re
from dataclasses import dataclass

from mindavatar.core.mindfile.models import SOURCE_ID_PATTERN

# [src:<source id>@<seconds>] for audio and video, [src:<source id>] for text.
# Seconds are whole numbers. Anything that does not match exactly is not a token.
CITATION_RE = re.compile(
    r"\[src:(?P<source_id>" + SOURCE_ID_PATTERN.strip("^$") + r")(?:@(?P<seconds>\d+))?\]"
)


@dataclass(frozen=True)
class Citation:
    source_id: str
    seconds: int | None
    start: int
    end: int


def extract_citations(text: str) -> list[Citation]:
    return [
        Citation(
            source_id=m["source_id"],
            seconds=int(m["seconds"]) if m["seconds"] is not None else None,
            start=m.start(),
            end=m.end(),
        )
        for m in CITATION_RE.finditer(text)
    ]

# Owner decision, 2026-12-16: what a person says in an interview or a podcast is
# less rehearsed than a keynote, so it is the better sign of what they think.
# These numbers multiply the fused rank score; a keynote must lose to an equal
# match from an interview. Change them here only, with the owner's word.
INTERVIEW_WEIGHT = 1.25
PODCAST_WEIGHT = 1.25
PANEL_WEIGHT = 1.1
KEYNOTE_WEIGHT = 0.85

_WEIGHTS = {
    "interview": INTERVIEW_WEIGHT,
    "podcast": PODCAST_WEIGHT,
    "panel": PANEL_WEIGHT,
    "keynote": KEYNOTE_WEIGHT,
}


def effective_kind(title: str, talk_kind: str | None) -> str:
    # The source list has no "podcast" kind; a podcast is recorded as an interview
    # or a talk, so the title decides.
    if "podcast" in title.lower():
        return "podcast"
    return talk_kind or "other"


def weight_for(kind: str) -> float:
    return _WEIGHTS.get(kind, 1.0)

from collections import Counter

from mindavatar.readers.youtube.find import Candidate
from mindavatar.readers.youtube.sort_rules import SortVerdict

TOP_CHANNELS = 15
UNKNOWN_YEAR = "unknown"


def _cell(text: str | None) -> str:
    return " ".join((text or "").split()).replace("|", "\\|")


def _length(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def _year(candidate: Candidate | None) -> str:
    date = candidate.upload_date if candidate else None
    return date[:4] if date else UNKNOWN_YEAR


def summary_text(verdicts: dict[str, SortVerdict], candidates: dict[str, Candidate]) -> str:
    counts = Counter(v.verdict for v in verdicts.values())
    accepted = [v for v in verdicts.values() if v.verdict == "accepted"]
    lines = ["# Sort summary", "", "## Verdicts", ""]
    for name in ("accepted", "doubtful", "rejected"):
        lines.append(f"- {name}: {counts[name]}")
    lines.append(f"- total: {len(verdicts)}")

    by_cell: Counter[tuple[str, str]] = Counter()
    kinds: set[str] = set()
    for v in accepted:
        kind = v.kind or "other"
        kinds.add(kind)
        by_cell[(_year(candidates.get(v.video_id)), kind)] += 1
    years = sorted({y for y, _ in by_cell}, key=lambda y: (y == UNKNOWN_YEAR, y))
    columns = sorted(kinds)
    lines += ["", "## Accepted by year and kind", ""]
    if years:
        lines.append("| year | " + " | ".join(columns) + " | all |")
        lines.append("|---|" + "---|" * (len(columns) + 1))
        for year in years:
            row = [by_cell[(year, k)] for k in columns]
            lines.append(f"| {year} | " + " | ".join(str(n) for n in row) + f" | {sum(row)} |")
    else:
        lines.append("No accepted videos yet.")

    channels = Counter(
        (candidates[v.video_id].channel or "unknown") for v in accepted if v.video_id in candidates
    )
    lines += ["", f"## Top {TOP_CHANNELS} channels by accepted videos", ""]
    top = sorted(channels.items(), key=lambda item: (-item[1], item[0]))[:TOP_CHANNELS]
    lines += [f"- {_cell(name)}: {n}" for name, n in top] or ["None yet."]

    seconds = sum(
        candidates[v.video_id].duration_s or 0.0 for v in accepted if v.video_id in candidates
    )
    lines += ["", f"Total accepted: {seconds / 3600:.1f} hours", ""]
    return "\n".join(lines)


def doubtful_text(verdicts: dict[str, SortVerdict], candidates: dict[str, Candidate]) -> str:
    doubtful = sorted(v.video_id for v in verdicts.values() if v.verdict == "doubtful")
    lines = ["# Doubtful videos", "", f"{len(doubtful)} videos need a look.", ""]
    for video_id in doubtful:
        verdict = verdicts[video_id]
        c = candidates.get(video_id)
        title = _cell(c.title if c else None) or video_id
        url = c.url if c else f"https://www.youtube.com/watch?v={video_id}"
        lines.append(
            f"- {title} | {_cell(c.channel if c else None) or 'unknown channel'} | "
            f"{_length(c.duration_s if c else None)} | {url} | {_cell(verdict.reason)}"
        )
    lines.append("")
    return "\n".join(lines)

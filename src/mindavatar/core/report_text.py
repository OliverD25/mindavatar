from mindavatar.core.report import LibraryReport, MissingList
from mindavatar.core.speakers import UNSURE_SHARE_LIMIT


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def _counts(counts: dict[str, int]) -> str:
    return ", ".join(f"{k} {v}" for k, v in counts.items()) or "none"


def _missing(label: str, item: MissingList) -> list[str]:
    if not item.count:
        return [f"  {label}: none"]
    shown = ", ".join(item.ids)
    more = f" (first {len(item.ids)} shown)" if item.count > len(item.ids) else ""
    return [f"  {label}: {item.count}{more}", f"    {shown}"]


def _year_table(report: LibraryReport) -> list[str]:
    years = sorted(set(report.sources.by_year) | set(report.person_words_by_year))
    lines = [f"  {'year':<6}{'talks':>6}{'hours':>8}{'own words':>11}"]
    for year in years:
        talks = report.sources.by_year.get(year, 0)
        hours = report.transcripts.transcript_hours_by_year.get(year, 0.0)
        words = report.person_words_by_year.get(year, 0)
        lines.append(f"  {year:<6}{talks:>6}{hours:>8.1f}{words:>11,}")
    if not years:
        lines.append("  (no talks yet)")
    return lines


def render_report_text(report: LibraryReport) -> str:
    s, t, sp = report.sources, report.transcripts, report.speakers
    lines = [
        f"Library report for {report.avatar_id} ({report.made_at})",
        "",
        f"Sources: {s.total}",
        f"  by state: {_counts(s.by_state)}",
        f"  by kind (kept sources): {_counts(s.by_talk_kind)}",
        "",
        "Transcripts",
        f"  {t.with_transcript} sources have one ({_pct(t.share_of_kept)} of the kept sources)",
        f"  by method: {_counts(t.by_method)}",
        f"  video: {t.video_hours:.1f} hours, transcript: {t.transcript_hours:.1f} hours",
        f"  words: {t.words:,}",
        f"  quality: {_counts(t.quality)}",
    ]
    if t.unreadable_lines:
        lines.append(f"  lines that could not be read: {t.unreadable_lines}")
    lines += [
        "",
        "Speakers",
        f"  marked: {sp.marked}, not marked: {sp.not_marked}",
        "  marked words: " + ", ".join(f"{k} {sp.words[k]:,}" for k in sp.words),
        f"  unsure share: {_pct(sp.unsure_share)}",
        f"  sources with more than {_pct(UNSURE_SHARE_LIMIT)} unsure: {sp.over_unsure_limit}",
        "",
        f"The person's own speech: {report.person_hours:.1f} hours",
        *_year_table(report),
        "",
    ]
    if report.finder is None:
        lines.append("Finder: no find files yet")
    else:
        f = report.finder
        lines += [
            "Finder",
            f"  candidates: {f.candidates} ({f.with_details} with details, "
            f"{f.unavailable} unavailable)",
        ]
        if f.verdicts is not None:
            lines.append(f"  sort verdicts: {_counts(f.verdicts)}")
        if f.last_run_at is not None:
            new = "unknown" if f.last_run_new_videos is None else str(f.last_run_new_videos)
            lines.append(f"  last run: {f.last_run_at}, new videos: {new} ({f.runs} runs)")
    m = report.missing
    lines += [
        "",
        "Still missing",
        *_missing("accepted, not fetched", m.accepted_not_fetched),
        *_missing("no transcript", m.no_transcript),
        *_missing("poor quality, not yet speech-to-text", m.poor_not_speech_to_text),
        *_missing("not marked", m.not_marked),
        *_missing("too much unsure", m.unsure_over_limit),
    ]
    return "\n".join(lines) + "\n"

from collections import defaultdict
from typing import Any

AXES = ("position", "reasoning", "facts")
MAX_POINTS = 2


def overall_of(row: dict[str, Any]) -> float:
    """One question on a 0-100 scale: the mean of the three axes, 2 points is 100."""
    return float(sum(row[a] for a in AXES)) / (len(AXES) * MAX_POINTS) * 100


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 2) if values else 0.0


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """rows: one per judged question, with id, kind and the three axis scores."""
    per_kind: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        per_kind[row["kind"]].append(row)
    return {
        "questions": len(rows),
        "mean": {a: _mean([r[a] for r in rows]) for a in AXES},
        "overall": _mean([overall_of(r) for r in rows]),
        "per_kind": {
            kind: {
                "questions": len(group),
                "mean": {a: _mean([r[a] for r in group]) for a in AXES},
                "overall": _mean([overall_of(r) for r in group]),
            }
            for kind, group in sorted(per_kind.items())
        },
    }


def report_text(score: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    """Ids and numbers only. The real answers and the judge's notes stay in the library."""
    lines = [
        f"# Fidelity score: {score['build_id']}",
        "",
        f"- Date: {score['date']}",
        f"- Questions: {score['questions']}",
        f"- Overall: {score['overall']} of 100",
        "- Scale per axis: 0 contradicts or misses, 1 matches in part, 2 matches.",
        "",
        "| Axis | Mean (0-2) |",
        "|---|---|",
        *[f"| {a} | {score['mean'][a]} |" for a in AXES],
        "",
        "| Kind | Questions | Overall |",
        "|---|---|---|",
        *[f"| {k} | {v['questions']} | {v['overall']} |" for k, v in score["per_kind"].items()],
        "",
        "## Lowest five questions",
        "",
        "| Question id | Position | Reasoning | Facts |",
        "|---|---|---|---|",
    ]
    lowest = sorted(rows, key=lambda r: (overall_of(r), r["id"]))[:5]
    lines += [f"| {r['id']} | {r['position']} | {r['reasoning']} | {r['facts']} |" for r in lowest]
    return "\n".join(lines) + "\n"

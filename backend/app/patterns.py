"""The winning-pattern library: what keeps recurring across competitor teardowns.

Each teardown ends with a JSON scorecard listing the components that made the
video work, each tagged with one of a fixed set of categories. Pooling them by
category across every teardown of a brand shows which moves the market keeps
using, how strong they are, and whether they transfer. Counting is done here,
in code; the model only labels each video.

The scorecard is model output, so every field is checked and anything
malformed is dropped rather than trusted.
"""
from __future__ import annotations

from dataclasses import dataclass

from .modules import COMPONENT_CATEGORIES, TRANSFER

OTHER = "أخرى"
EXAMPLES_PER_CATEGORY = 6
MAX_TEXT = 300


@dataclass
class Teardown:
    run_id: str
    title: str
    competitor: str
    created_at: str
    approved: bool
    scores: dict


def _text(value, limit: int = MAX_TEXT) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _strength(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return max(1, min(10, round(value)))


def clean_component(raw) -> dict | None:
    if not isinstance(raw, dict) or not _text(raw.get("name")):
        return None
    category = _text(raw.get("category"))
    transferable = _text(raw.get("transferable"))
    return {
        "name": _text(raw.get("name"), 120),
        "category": category if category in COMPONENT_CATEGORIES else OTHER,
        "timestamp": _text(raw.get("timestamp"), 40),
        "why": _text(raw.get("why")),
        "strength": _strength(raw.get("strength")),
        "transferable": transferable if transferable in TRANSFER else "",
    }


def pool(teardowns: list[Teardown]) -> dict:
    categories: dict[str, dict] = {}
    formulas = []
    competitors: dict[str, int] = {}
    for item in teardowns:
        scores = item.scores if isinstance(item.scores, dict) else {}
        competitors[item.competitor] = competitors.get(item.competitor, 0) + 1
        total = scores.get("total")
        formula = _text(scores.get("formula"))
        if formula:
            formulas.append({
                "run_id": item.run_id, "title": item.title, "competitor": item.competitor,
                "formula": formula, "approved": item.approved, "created_at": item.created_at,
                "total": total if isinstance(total, (int, float)) and not isinstance(total, bool) else None,
            })
        components = scores.get("components")
        for raw in components if isinstance(components, list) else []:
            component = clean_component(raw)
            if component is None:
                continue
            bucket = categories.setdefault(component["category"], {"videos": set(), "items": []})
            bucket["videos"].add(item.run_id)
            bucket["items"].append({**component, "run_id": item.run_id, "title": item.title,
                                    "competitor": item.competitor})

    result = []
    for name, bucket in categories.items():
        rated = [c["strength"] for c in bucket["items"] if c["strength"] is not None]
        examples = sorted(bucket["items"], key=lambda c: -(c["strength"] or 0))
        result.append({
            "category": name,
            "videos": len(bucket["videos"]),
            "competitors": len({c["competitor"] for c in bucket["items"]}),
            "avg_strength": round(sum(rated) / len(rated), 1) if rated else None,
            "transferable": sum(1 for c in bucket["items"] if c["transferable"] == TRANSFER[0]),
            "count": len(bucket["items"]),
            "examples": examples[:EXAMPLES_PER_CATEGORY],
        })
    # Most widespread first: a move several competitors use independently is
    # the market's evidence that it works; strength breaks ties.
    result.sort(key=lambda c: (-c["videos"], -c["competitors"], -(c["avg_strength"] or 0)))
    formulas.sort(key=lambda f: -(f["total"] or 0))
    return {
        "videos": len(teardowns),
        "competitors": [{"name": k, "videos": v} for k, v in
                        sorted(competitors.items(), key=lambda kv: -kv[1])],
        "categories": result,
        "formulas": formulas,
    }

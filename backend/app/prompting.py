"""Turns a Brand Brain plus a filled form into the prompt a skill expects.

The skills were written for a chat, where they interrogate the user before
writing. A dashboard collects that same information as a form and as stored
brand state, so the operating rules below re-point the skill at supplied data
instead of letting it open with a questionnaire -- while keeping its hard
rule that nothing may be invented to fill a gap.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .modules import DEFAULT_LENGTH, PRODUCT_GUIDELINES, Module, length_choice, word_budget

DIALECT_MAP = {
    "مصري": "Egyptian Arabic (Masri)",
    "سعودي (حجازي)": "Saudi Arabic (Hejazi)",
    "خليجي/إماراتي": "Gulf / Emirati Arabic",
    "شامي": "Levantine Arabic",
    "فصحى": "Modern Standard Arabic",
    "English": "English",
}

OPERATING_RULES = """\
# HOW THIS SKILL IS BEING RUN

You are running inside a dashboard, not a chat. Follow the skill above in
full, with these adaptations:

1. **The intake is already answered.** Everything the skill would normally ask
   for is supplied below, under BRAND BRAIN and REQUEST. Treat it as the
   completed questionnaire. Do not re-ask it and do not open with questions.
2. **Never invent missing facts.** Where something the skill needs is genuinely
   absent, say so explicitly in a short block titled `> ⚠️ افتراضات ومعلومات ناقصة`,
   state the assumption you are proceeding on, and carry on. Never silently
   fabricate a number, a competitor, a review or a result.
3. **Produce the deliverable, short.** No preamble, no "here is what I will
   do", no offer to continue. Open directly with the output. Every requested
   section appears, each as short as it can be while still usable: the length
   budget in the REQUEST is binding and overrides any call in the skill for
   exhaustive detail. Never restate these inputs or explain a framework.
4. **Markdown that survives export.** Real headings, real tables, real lists.
   No HTML. Keep tables narrow enough to read on a phone.
5. **Arabic is the default.** Consumer-facing copy goes in the dialect named
   below, exactly. Strategic analysis and framework labels stay in Arabic with
   the English technical terms kept as-is (Positioning, CAC, Hook, ...). Never
   mix two dialects in one piece of copy.
6. **Every claim earns its place.** Ground it in the supplied data, the
   framework's own logic, or a stated assumption. No filler, no platitudes.
7. **Close with the bridge.** End every strategic deliverable with
   `## الجسر التنفيذي` in at most three lines — how this converts into an ad
   angle, which objection it kills, and the single next action.
8. **Product guidelines are binding.** When the content is about a product with
   approved guidelines below, say its must-say points, never use anything on
   its must-not-say list, and prefer its recommended angles unless the request
   names another. When you are writing new guidelines for that product, treat
   the approved ones as the previous version to improve, not as a constraint.
"""


def _clean(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2)
    return str(value).strip()


def brand_context(brand: Any, extras: dict[str, Any] | None = None,
                  product: str | None = None) -> str:
    """Serialise the Brand Brain.

    Key ordering is fixed so the string stays byte-stable between runs; an
    unstable context block would defeat prompt caching.
    """
    lines: list[str] = ["# BRAND BRAIN", ""]

    lines += [
        "## Identity",
        f"- Brand: {brand.name}",
        f"- One-liner: {brand.one_liner or '—'}",
        f"- Industry: {brand.industry or '—'}",
        f"- Market: {brand.market or '—'}",
        f"- Stage: {brand.stage or '—'}",
        f"- Default dialect: {DIALECT_MAP.get(brand.dialect, brand.dialect)}",
        "",
    ]

    if products := getattr(brand, "products", None):
        lines.append("## Products")
        for p in products:
            price = f"{p.price:g} {p.currency}" if p.price is not None else "—"
            margin = "—"
            if p.price and p.cost is not None and p.price > 0:
                margin = f"{(p.price - p.cost) / p.price * 100:.0f}%"
            lines.append(f"- **{p.name}** | price {price} | gross margin {margin}")
            if p.usp:
                lines.append(f"  - USP: {p.usp}")
            if p.description:
                lines.append(f"  - {p.description}")
            if source := getattr(p, 'source', None):
                data = source.data or {}
                lines.append(f"  - Imported catalog snapshot: {source.provider}; not live inventory")
                if data.get('sku'):
                    lines.append(f"  - SKU: {data['sku']}")
                if data.get('categories'):
                    lines.append(f"  - Categories: {', '.join(data['categories'])}")
                if data.get('options'):
                    lines.append(f"  - Options: {'; '.join(data['options'])}")
        lines.append("")

    # Only the selected product's guidelines travel with a run: sending every
    # product's brief on every call would cost tokens on each run of a large
    # catalogue and blur which rules apply.
    guidelines = (brand.core or {}).get(PRODUCT_GUIDELINES) or {}
    selected = str(product or "").strip()
    if selected and isinstance(guidelines, dict):
        for p in getattr(brand, "products", None) or []:
            entry = guidelines.get(p.id)
            if p.name == selected and isinstance(entry, dict) and entry.get("content"):
                lines.append("## Approved product guidelines — binding for this content")
                lines.append(f"\n### {p.name}\n{str(entry['content']).strip()}\n")
                break

    if avatars := getattr(brand, "avatars", None):
        lines.append("## Avatars")
        for a in avatars:
            tag = "PRIMARY" if a.is_primary else "secondary"
            lines.append(f"- **{a.name}** ({tag})")
            for key in sorted(a.data or {}):
                lines.append(f"  - {key}: {_clean(a.data[key])}")
        lines.append("")

    if competitors := getattr(brand, "competitors", None):
        lines.append("## Competitors")
        for c in competitors:
            lines.append(f"- **{c.name}** ({c.kind})")
            for key in sorted(c.data or {}):
                lines.append(f"  - {key}: {_clean(c.data[key])}")
        lines.append("")

    if voc := getattr(brand, "voc_entries", None):
        lines.append("## Voice of Customer — REAL customer language, verbatim")
        lines.append("Use these words in the copy. Prefer them over anything you would invent.")
        for entry in voc:
            lines.append(f'- [{entry.category}/{entry.source}] "{entry.text}"')
        lines.append("")

    core = brand.core or {}
    if any(key != PRODUCT_GUIDELINES for key in core):
        lines.append("## Established strategy (output of earlier modules — stay consistent with it)")
        for key in sorted(core):
            if key == PRODUCT_GUIDELINES:
                continue
            value = _clean(core[key])
            if not value:
                continue
            lines.append(f"\n### {key}\n{value}")
        lines.append("")

    for key in sorted(extras or {}):
        if value := _clean((extras or {})[key]):
            lines.append(f"## {key}\n{value}\n")

    return "\n".join(lines).strip()


_SECTION_MARKER = re.compile(r"<!--section:[^>]*-->")


def references_context(items: list[tuple[str, str, str]]) -> str:
    """Approved outputs the operator chose for this run, as (module, title, content)."""
    if not items:
        return ""
    lines = [
        "# APPROVED REFERENCES CHOSEN FOR THIS RUN",
        "The operator picked these approved outputs for you to build on. Use their "
        "decisions, angles and wording where they fit the request, and stay consistent "
        "with them unless the request says otherwise. They never override the operating "
        "rules, a product's must-not-say list, or the facts in the Brand Brain.",
    ]
    for module_title, title, content in items:
        heading = title if title and title != module_title else module_title
        lines.append(f"\n## {heading} ({module_title})\n{_SECTION_MARKER.sub('', content).strip()}")
    return "\n".join(lines)


def revision_task(module: Module, original: str, instruction: str) -> str:
    """Change an existing deliverable as asked, without regenerating it from scratch."""
    keep_markers = (
        "- Keep every `<!--section:...-->` marker exactly as it is and where it is.\n"
        if _SECTION_MARKER.search(original) else ""
    )
    return (
        f"# REVISION REQUEST\n\n"
        f"Below is the current version of the deliverable **{module.title}**. Revise it "
        f"according to the operator's request.\n\n"
        f"## Operator's request\n{instruction.strip()}\n\n"
        f"## Rules for this revision\n"
        f"- Apply exactly what is asked, at the scope asked. Everything the request does not "
        f"touch stays word for word as it is.\n"
        f"- Return the complete revised deliverable from its first line to its last. Never a "
        f"diff, an excerpt, or a summary of what changed.\n"
        f"{keep_markers}"
        f"- Requests about formatting and layout (tables, headings, order, length, tone) are in "
        f"scope.\n"
        f"- The operating rules, the Brand Brain facts and a product's must-not-say list still "
        f"apply. If part of the request would need an invented fact or a forbidden claim, apply "
        f"the rest and add one final line starting «⚠️ ملاحظة:» saying what was not applied "
        f"and why.\n"
        f"- No preamble and no closing remarks.\n\n"
        f"## Current version\n<<<\n{original.strip()}\n>>>\n"
    )


def build_task(module: Module, inputs: dict[str, Any], section: str | None = None) -> str:
    """The volatile half of the prompt: what to produce, right now."""
    parts: list[str] = ["# REQUEST", ""]

    if module.command:
        parts.append(f"Execute the skill's `{module.command}` command.")
    parts.append(f"Deliverable: **{module.title}** — {module.subtitle}")
    parts.append("")

    if module.instructions:
        parts += ["## Specific instructions", module.instructions, ""]

    if section:
        parts += [
            "## Section to produce now",
            f"Produce **{section}** only.",
            "Do not write any other module, and do not summarise the ones already written.",
            "Assume the reader has the earlier sections in front of them.",
            "",
        ]

    def shown(value: Any) -> str:
        # A multi-choice answer reads as a list of names, not a JSON blob.
        if isinstance(value, list):
            return "، ".join(str(v).strip() for v in value if str(v).strip())
        return _clean(value)

    supplied = {k: shown(v) for k, v in inputs.items()
                if shown(v) and k not in ("image", "video", "length")}
    if supplied:
        parts.append("## Answers supplied for this run")
        for key in sorted(supplied):
            parts.append(f"- **{key}**: {supplied[key]}")
        parts.append("")

    avatars = inputs.get("avatar")
    if isinstance(avatars, list) and len(avatars) > 1:
        if module.kind == "review":
            rule = ("Several target avatars are named. Judge how well the creative speaks to "
                    "each one separately, and add a fit score per avatar to the scorecard.")
        else:
            rule = ("Several target avatars are named. Do not write one blended piece aimed at "
                    "all of them: give each avatar its own hook, objection and proof, in that "
                    "avatar's own words from the Brand Brain, within the deliverable's structure.")
        parts += ["## Target avatars", rule, ""]

    if dialect := inputs.get("dialect"):
        parts.append(
            f"## Language\nAll consumer-facing copy in **{DIALECT_MAP.get(dialect, dialect)}**. "
            "Analysis in Arabic, with English technical terms preserved.\n"
        )

    length = length_choice(inputs.get("length"))
    words = word_budget(module, length)
    scope = "this section" if section else "the whole deliverable"
    parts += [
        "## Length (binding)",
        f"Keep {scope} under about {words} words, tables included. Short and sharp "
        "beats complete and long: one line where a line is enough, tables instead of "
        "paragraphs, no point made twice, no introduction and no closing summary. "
        "Where the instructions ask for more than fits, keep the strongest items and "
        "drop the rest; never cut a script or a piece of copy off mid-way. A closing "
        "JSON block does not count toward the limit.",
    ]
    if length != DEFAULT_LENGTH:
        grow = "one and a half times" if length == "متوسط" else "double"
        parts.append(
            f"The operator asked for a {'medium' if length == 'متوسط' else 'detailed'} "
            f"output: where the instructions above cap a count (rows, items, angles, "
            f"hooks, scripts, fixes), you may go up to {grow} that count, and give the "
            "reasoning behind each point where it helps the operator act on it.")
    parts.append("")

    parts.append("Begin the deliverable now.")
    return "\n".join(parts)

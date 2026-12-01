"""Catch a script that repeats itself before it is recorded.

Dry-run #85 narrated the same GDP figure in separate scenes and opened with a hook
that pre-told the story word for word. The editor cannot fix that — by the time a
frame is on screen the words are already spoken, and no cut makes a second "7.9%"
feel like new information.

Everything here works on the script *before* TTS, returns concrete findings with
the story id they belong to, and never rewrites text itself: it reports, the
script manager repairs.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Sequence

# Devanagari digits map to ASCII so "७.९" and "7.9" are the same figure.
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# A figure worth watching: a number with an optional unit/percent, e.g. 7.9%, ₹1.2 लाख करोड़,
# 45,000 करोड़, 2026. Years are excluded because they are legitimately repeated in a timeline.
_FIGURE_RE = re.compile(
    r"(?<![\d.,\u202f])"
    r"(\d{1,3}(?:[,\u202f]\d{2,3})+|\d+(?:\.\d+)?)"  # grouped 1,45,000 or plain 7.9
    r"(\s*(?:प्रतिशत|%|करोड़|लाख|हज़ार|हजार|अरब|ट्रिलियन|बिलियन|मिलियन|किमी|km|°))?",
)
_YEAR_LIKE = re.compile(r"^(19|20)\d{2}$")

# Hindi function words: they carry no information on their own, so overlapping them is
# not repetition. Used when comparing a hook to the story it opens.
_STOPWORDS = {
    "का", "के", "की", "को", "में", "से", "पर", "और", "है", "हैं", "था", "थी", "थे", "हो",
    "गया", "गई", "गए", "कि", "यह", "वह", "ये", "वो", "एक", "भी", "तो", "ने", "जो", "कर",
    "किया", "करने", "लिए", "साथ", "आज", "अब", "नहीं", "हुआ", "हुई", "हुए", "दिया",
}


@dataclass
class Finding:
    kind: str  # repeated_figure | hook_repeats_story | repeated_sentence | flat_structure
    severity: str  # critical | major | minor
    detail: str
    scene_ids: List[str] = field(default_factory=list)
    fix: str = ""


@dataclass
class ScriptAudit:
    findings: List[Finding] = field(default_factory=list)
    figures: Dict[str, List[str]] = field(default_factory=dict)
    hook_overlap: float = 0.0
    scene_count: int = 0

    @property
    def ok(self) -> bool:
        return not [f for f in self.findings if f.severity == "critical"]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "findings": [asdict(f) for f in self.findings],
            "figures": self.figures,
            "hook_overlap": round(self.hook_overlap, 3),
            "scene_count": self.scene_count,
        }


def _norm(text: str) -> str:
    return str(text or "").translate(_DIGITS).replace("\u202f", " ").strip()


def tokens(text: str) -> List[str]:
    return [t for t in re.findall(r"[\w\u0900-\u097F.%-]+", _norm(text).lower()) if t]


def content_tokens(text: str) -> List[str]:
    """Tokens that carry meaning: stopwords dropped, digits kept."""
    return [t for t in tokens(text) if t not in _STOPWORDS]


def figures_in(text: str) -> List[str]:
    """Distinct figures (with their unit) that a line claims."""
    out: List[str] = []
    for raw_num, unit in _FIGURE_RE.findall(_norm(text)):
        if _YEAR_LIKE.match(raw_num):
            continue
        unit = unit.strip()
        # "%" attaches directly (6.5%); word units get a space (7.9 प्रतिशत)
        if unit == "%":
            fig = f"{raw_num}%"
        elif unit:
            fig = f"{raw_num} {unit}"
        else:
            fig = raw_num
        if fig not in out:
            out.append(fig)
    return out


def _segments(script: Any) -> List[Dict[str, Any]]:
    """Normalise the various script shapes into [{scene_id, story_id, text}]."""
    rows: List[Dict[str, Any]] = []
    beats = (
        script.get("beats")
        if isinstance(script, dict)
        else getattr(script, "beats", None)
    ) or []
    if not beats and isinstance(script, dict):
        beats = script.get("scenes") or script.get("stories") or []
    for i, b in enumerate(beats):
        if isinstance(b, str):
            rows.append({"scene_id": f"scene_{i:03d}", "story_id": "", "text": b})
            continue
        get = b.get if isinstance(b, dict) else lambda k, d="", _b=b: getattr(_b, k, d)
        sid = str(get("scene_id", None) or get("id", None) or f"scene_{i:03d}")
        story = str(get("story_id", None) or get("story", None) or "")
        parts = get("parts", None) or []
        text = str(get("text", None) or get("say", None) or "")
        if parts and not text:
            text = " ".join(
                str(p.get("say", "") if isinstance(p, dict) else getattr(p, "say", ""))
                for p in parts
            )
        rows.append({"scene_id": sid, "story_id": story, "text": text})
    return rows or ([] if not isinstance(script, dict) else [])


def audit_script(
    script: Any,
    *,
    hook_text: str = "",
    max_hook_overlap: float = 0.65,
) -> ScriptAudit:
    """Find repetition in a script and name the scenes involved.

    Deliberately conservative: it flags a figure repeated in *different* stories
    (where a second mention is almost always a leftover) and a hook that restates
    its story. It does not flag a figure repeated inside one story, because
    "7.9% ... 7.9%" in a single sentence is emphasis, not duplication.
    """
    rows = _segments(script)
    audit = ScriptAudit(scene_count=len(rows))

    seen_sentences: Dict[str, str] = {}
    sentence_hits: Dict[str, int] = {}
    seen_figures: Dict[str, str] = {}

    for row in rows:
        text = row["text"].strip()
        if not text:
            continue
        story = row["story_id"] or row["scene_id"]

        # 1. the same sentence twice is never editorial.
        # Severity scales with how much of the *story* is being repeated: one refrain
        # across many stories is thin writing (a template), whereas a whole duplicated
        # story is a copy-paste and must block. Escalating on the second sighting rather
        # than the first keeps a legitimate refrain from failing an otherwise fine script.
        key = " ".join(content_tokens(text))
        if key and len(key.split()) >= 4:
            if key in seen_sentences:
                count = sentence_hits[key] + 1
                sentence_hits[key] = count
                audit.findings.append(
                    Finding(
                        kind="repeated_sentence",
                        severity="critical" if count > 2 else "minor",
                        detail=f"'{text[:70]}' appears {count} times",
                        scene_ids=[seen_sentences[key], row["scene_id"]],
                        fix=(
                            "delete the duplicate — the viewer hears the same sentence twice"
                            if count > 2
                            else "vary this line; it is reused across stories"
                        ),
                    )
                )
            else:
                seen_sentences[key] = row["scene_id"]
                sentence_hits[key] = 1

        # 2. a figure may not be the news in two different stories
        for fig in figures_in(text):
            title = fig + (" " if False else "")
            owner = seen_figures.get(fig)
            if owner is not None and owner != story:
                audit.figures.setdefault(fig, []).append(row["scene_id"])
                audit.findings.append(
                    Finding(
                        kind="repeated_figure",
                        severity="major",
                        detail=f"figure '{fig.strip()}' is used in two stories",
                        scene_ids=[owner, row["scene_id"]],
                        fix=(
                            f"keep '{fig.strip()}' in one story and replace the other mention "
                            "with a different fact — or cut it"
                        ),
                    )
                )
            elif owner is None:
                seen_figures[fig] = story
                audit.figures.setdefault(fig, []).append(row["scene_id"])
            del title

    # 3. the hook must tease, not pre-tell
    if hook_text and rows:
        hook = set(content_tokens(hook_text))
        first_story = rows[0]["story_id"] or rows[0]["scene_id"]
        # Compare the hook against the story EXCLUDING the beat that contains it —
        # otherwise the hook always overlaps itself by 100% and every script fails.
        rest = [
            r["text"]
            for r in rows[1:]
            if (r["story_id"] or r["scene_id"]) == first_story
        ]
        if not rest:
            rest = [r["text"] for r in rows[1:3]]
        story = set(content_tokens(" ".join(rest)))
        if hook and story:
            overlap = len(hook & story) / max(1, len(hook))
            audit.hook_overlap = overlap
            if overlap >= max_hook_overlap:
                audit.findings.append(
                    Finding(
                        kind="hook_repeats_story",
                        severity="critical",
                        detail=f"hook shares {overlap:.0%} of its content words with the story",
                        scene_ids=[rows[0]["scene_id"]],
                        fix=(
                            "the hook should raise the question; let the story answer it. "
                            "Keep one striking fact, drop the rest of the sentence"
                        ),
                    )
                )

    # 4. a bulletin with nothing but one story is not a bulletin
    stories = {r["story_id"] for r in rows if r["story_id"]}
    if len(rows) >= 3 and len(stories) <= 1 and rows[0]["story_id"]:
        audit.findings.append(
            Finding(
                kind="flat_structure",
                severity="minor",
                detail="every beat belongs to one story — a bulletin needs several",
                scene_ids=[r["scene_id"] for r in rows[:5]],
                fix="mark story boundaries, or use the single-story explainer profile",
            )
        )
    return audit


def unused_figures(audit: ScriptAudit, max_mentions: int = 1) -> List[str]:
    """Figures mentioned more often than the profile allows."""
    return [fig for fig, scenes in audit.figures.items() if len(scenes) > max_mentions]


def summarise(audit: ScriptAudit) -> str:
    if not audit.findings:
        return "script audit: clean"
    parts = [f"{f.severity}: {f.kind} ({f.detail})" for f in audit.findings[:4]]
    return "script audit: " + "; ".join(parts)


def applies_to_profile(profile: str) -> bool:
    """Every short profile dedupes; long-form does too but tolerates callbacks."""
    return profile in {
        "daily_news_bulletin",
        "news_short",
        "repurposed_news_short",
        "knowledge_short",
        "documentary_long",
    }


def collect_figures(rows: Iterable[Dict[str, Any]]) -> Dict[str, Sequence[str]]:
    out: Dict[str, List[str]] = {}
    for r in rows:
        for f in figures_in(str(r.get("text", ""))):
            out.setdefault(f, []).append(str(r.get("scene_id", "")))
    return out

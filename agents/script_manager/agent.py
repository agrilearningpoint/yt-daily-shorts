"""Script Manager Agent — generates and validates structured Hindi scripts."""

from __future__ import annotations

import re

from core.duration import WORDS_PER_SEC, bounds, estimate_seconds
from dataclasses import dataclass, field
from typing import Any, Dict, List

from agents.base_agent import AgentResult, BaseAgent

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
SYSTEM_PROMPT = (
    "You write accurate, engaging Hindi (Devanagari) scripts for YouTube Shorts. "
    "You never invent facts. You always answer with a single valid JSON object."
)


@dataclass
class Scene:
    scene_number: int = 0
    narration: str = ""
    on_screen_text: str = ""
    visual_keywords: str = ""
    image_query: str = ""
    sources: List[str] = field(default_factory=list)
    category: str = ""  # news section, e.g. "रक्षा", "खेल"
    headline: str = ""  # source headline (for the description)
    source_name: str = ""
    # Small visual beats: each part = a few spoken words + exactly what the screen shows meanwhile.
    parts: List[Dict[str, str]] = field(default_factory=list)
    section: str = ""  # news: "national" | "international"


@dataclass
class Script:
    title: str = ""
    hook: str = ""
    scenes: List[Scene] = field(default_factory=list)
    total_duration: float = 0.0
    language: str = "hi"
    video_type: str = ""
    sources: List[str] = field(default_factory=list)
    outro: str = ""

    def word_count(self) -> int:
        return (
            len(self.hook.split())
            + sum(len(s.narration.split()) for s in self.scenes)
            + len(self.outro.split())
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "hook": self.hook,
            "scenes": [vars(s) for s in self.scenes],
            "total_duration": self.total_duration,
            "language": self.language,
            "video_type": self.video_type,
            "sources": self.sources,
            "word_count": self.word_count(),
            "outro": self.outro,
        }


_DANGLING_HINDI = {
    "में",
    "की",
    "के",
    "को",
    "से",
    "पर",
    "ने",
    "का",
    "और",
    "तथा",
    "एवं",
    "या",
    "कि",
    "एक",
    "यह",
    "वह",
    "इस",
    "उस",
}


def _clean_complete_hindi_trim(words: List[str], limit: int) -> str:
    """Trim Hindi words cleanly without leaving dangling postpositions/conjunctions."""
    if len(words) <= limit:
        text = " ".join(words).strip()
        return text if text.endswith(("।", ".", "?", "!")) else text.rstrip(",;:") + "।"
    # Prefer ending right at a full sentence delimiter within [max(5, limit-6) .. limit]
    for idx in range(limit - 1, max(4, limit - 7), -1):
        if words[idx].endswith(("।", ".", "?", "!")):
            return " ".join(words[: idx + 1])
    cut = list(words[:limit])
    while len(cut) > 5 and cut[-1].rstrip("।,.?!") in _DANGLING_HINDI:
        cut.pop()
    text = " ".join(cut).rstrip(",;:.?!") + "।"
    return text


def resplit_parts(parts: List[Dict[str, str]], text: str) -> List[Dict[str, str]]:
    """Re-distribute corrected narration over the existing visual beats.

    The old version cut the text by WORD COUNT ("take 4 words, then 5 words"), which is how a
    story ended up as "बिसलेरी के" on one picture and "पानी के सैंपल में कोलीफॉर्म" on the next:
    no image can illustrate half a noun phrase. When the number of beats is unchanged the text is
    now split at sentence boundaries (danda), falling back to word share only if the sentences do
    not fit; a beat is never cut in the middle of a phrase if a boundary is available.
    """
    if not parts or not text.strip():
        return parts
    if len(parts) == 1:
        return [{**parts[0], "say": text.strip()}]

    sentences = [x.strip() for x in _SENT_SPLIT.split(text.strip()) if x.strip()]
    if len(sentences) == len(parts):
        # the common case: one sentence per beat, exactly as written
        return [{**p, "say": sent} for p, sent in zip(parts, sentences)]

    # more sentences than beats: pack consecutive sentences into the existing beat count
    if len(sentences) > len(parts):
        buckets: List[List[str]] = [[] for _ in parts]
        per = len(sentences) / len(parts)
        for i, sent in enumerate(sentences):
            buckets[min(int(i / per), len(parts) - 1)].append(sent)
        return [
            {**p, "say": " ".join(b).strip()}
            for p, b in zip(parts, buckets)
            if " ".join(b).strip()
        ]

    # fewer sentences than beats: fall back to word share, but never start a beat on a function word
    words = text.split()
    sizes = [max(1, len(p.get("say", "").split())) for p in parts]
    total, out, i = sum(sizes), [], 0
    for k, (p, sz) in enumerate(zip(parts, sizes)):
        take = len(words) - i if k == len(parts) - 1 else max(1, round(len(words) * sz / total))
        chunk = words[i : i + take]
        i += take
        if chunk:
            out.append({**p, "say": " ".join(chunk)})
    return merge_fragment_parts(out or parts)


# A visual beat must be a complete thought. These are the Hindi function words that can never
# START or END a separate on-screen beat: "बिसलेरी के" / "ने संयुक्त कार्रवाई" are not pictures,
# they are fragments of the sentence on either side.
from core.duration import PART_MAX_WORDS

_SENT_SPLIT = re.compile(r"(?<=[।!?])\s+")
_HI_TAIL_STARTERS = {
    "के", "का", "की", "को", "में", "से", "ने", "पर", "और", "या", "तथा", "है", "हैं", "था", "थी",
    "थे", "गया", "गई", "गए", "किया", "कर", "करते", "करता", "हुआ", "हुई", "हुए", "जबकि", "लेकिन",
    "कि", "जो", "वो", "वह", "यह", "इस", "उस", "एक", "दो",
}


def _dangling(word: str) -> bool:
    return (word or "").strip().strip("।,!?;:").lower() in _HI_TAIL_STARTERS


def merge_fragment_parts(parts: list[dict[str, str]], min_words: int = 3) -> list[dict[str, str]]:
    """Join visual beats that cannot stand on their own, so one picture = one complete idea.

    The template asks the writer to keep every beat self-contained, but a model that splits a
    two-sentence story into four fragments ("पश्चिम बंगाल के जलपाईगुड़ी में" / "बिसलेरी के" /
    "पानी के सैंपल में कोलीफॉर्म" / "बैक्टीरिया मिला है।") produces beats no image can match:
    "बिसलेरी के" has no subject and no verb. Those are merged into the neighbour that completes
    them — the words are preserved, only the beat boundaries change.

    Two beats of four-plus words are left alone even if one ends on a function word: a beat may
    legitimately end mid-phrase when the NEXT beat's picture continues the same scene.
    """
    if len(parts) < 2:
        return parts
    out: list[dict[str, str]] = []
    for part in parts:
        say = (part.get("say") or "").strip()
        words = say.split()
        if not words:
            continue
        # A true fragment has one of two shapes:
        #   * it OPENS on a function word — "ने संयुक्त कार्रवाई" continues the previous sentence;
        #   * it is a bare phrase ending on one — "बिसलेरी के" / "पानी के सैंपल में" — with no verb,
        #     no danda and not more than a couple of words.
        # A short but complete clause ("सीरीज़ जीती।") is NOT a fragment and must stay its own beat.
        opens_dangling = _dangling(words[0])
        closes_dangling = _dangling(words[-1]) and not say.rstrip().endswith(("।", "!", "?"))
        fragment = opens_dangling or (closes_dangling and len(words) <= 3)
        if out and fragment:
            out[-1]["say"] = f"{out[-1]['say'].rstrip()} {say}".strip()
            # a fragment never has the better picture: keep the beat it joined
        else:
            out.append(dict(part))
    return out


def parse_script(
    data: Dict[str, Any],
    video_type: str,
    fallback_sources: List[str],
    items: List[Dict[str, Any]] = None,
) -> Script:
    items = items or []
    sources = [
        s for s in (data.get("sources") or []) if isinstance(s, str) and s.startswith("http")
    ]
    if video_type != "news":  # knowledge: always credit every page the research actually read
        sources = list(
            dict.fromkeys(
                sources
                + [s for s in fallback_sources if isinstance(s, str) and s.startswith("http")]
            )
        )
    scenes = []
    raw_scenes = data.get("scenes") or []
    if video_type == "news" and (
        data.get("today") or data.get("national") or data.get("international")
    ):
        # Order is the product: today (date/parv → rashifal → trading) then national then international.
        raw_scenes = (
            [{**s, "section": "today"} for s in (data.get("today") or []) if isinstance(s, dict)]
            + [
                {**s, "section": "national"}
                for s in (data.get("national") or [])
                if isinstance(s, dict)
            ]
            + [
                {**s, "section": "international"}
                for s in (data.get("international") or [])
                if isinstance(s, dict)
            ]
        )
    for idx, sc in enumerate(raw_scenes, 1):
        if not isinstance(sc, dict):
            continue
        parts = []
        for pt in sc.get("parts") or []:
            if isinstance(pt, dict) and str(pt.get("say", "")).strip():
                parts.append(
                    {
                        k: str(pt.get(k, "") or "").strip()[:200]
                        for k in ("say", "visual", "entity", "search", "source")
                    }
                )
        parts = merge_fragment_parts(parts)
        # merging can produce a beat that is too long for a single picture: split it back, but
        # at a sentence boundary this time, so both halves are complete thoughts
        too_long = [p for p in parts if len(p.get("say", "").split()) > PART_MAX_WORDS]
        if too_long:
            rebuilt = []
            for part in parts:
                say = (part.get("say") or "").strip()
                if len(say.split()) <= PART_MAX_WORDS:
                    rebuilt.append(part)
                    continue
                sents = [x.strip() for x in _SENT_SPLIT.split(say) if x.strip()]
                if len(sents) > 1:
                    for chunk in sents:
                        rebuilt.append({**part, "say": chunk})
                else:  # one long sentence: keep it whole rather than cut a noun phrase
                    rebuilt.append(part)
            parts = rebuilt
        narration = (
            " ".join(p["say"] for p in parts) if parts else str(sc.get("narration", "")).strip()
        )
        if not narration:
            continue
        if not parts:
            parts = [
                {
                    "say": narration,
                    "visual": str(sc.get("visual_keywords", "")),
                    "entity": str(sc.get("image_query", "")),
                    "search": str(sc.get("visual_keywords", "")),
                    "source": "entity" if sc.get("image_query") else "stock",
                }
            ]
        item = {}
        category = str(sc.get("category", "")).strip()[:20]
        section = str(sc.get("section", "")).strip()
        if video_type == "news" and section:
            category = {"international": "अंतरराष्ट्रीय", "today": "आज"}.get(section, "राष्ट्रीय")
        sc_sources = [
            s for s in (sc.get("sources") or []) if isinstance(s, str) and s.startswith("http")
        ]
        src = sc.get("src")
        try:
            if src is not None and 1 <= int(str(src).strip("[] ")) <= len(items):
                item = items[int(str(src).strip("[] ")) - 1]
                sc_sources = [item.get("source_url", "")] + sc_sources
        except ValueError:
            pass
        if not sc_sources and video_type != "news":
            sc_sources = list(sources)
        scenes.append(
            Scene(
                scene_number=idx,
                narration=narration,
                on_screen_text=str(sc.get("on_screen_text", "")).strip()[:40],
                visual_keywords=str(
                    sc.get("visual_keywords") or sc.get("visual_instructions") or ""
                ).strip()[:80],
                image_query=str(sc.get("image_query", "") or parts[0].get("entity", "")).strip()[
                    :80
                ],
                sources=[u for u in dict.fromkeys(sc_sources) if u],
                category=category,
                headline=str(item.get("title", "")).strip()[:160],
                source_name=str(item.get("source_name", "")).strip(),
                parts=parts,
                section=section,
            )
        )
    all_sources = list(dict.fromkeys(sources + [u for s in scenes for u in s.sources]))
    return Script(
        title=str(data.get("title", "")).strip(),
        hook=str(data.get("hook", "")).strip(),
        scenes=scenes,
        video_type=video_type,
        sources=all_sources,
        outro=str(data.get("outro", "")).strip(),
    )


class ScriptManagerAgent(BaseAgent):
    name = "script_manager"

    def __init__(self, config, state_manager, llm=None):
        super().__init__(config, state_manager)
        self.llm = llm

    def _targets(self) -> dict:
        t = getattr(self, "targets", None)
        if t:
            return t
        v = self.config.video
        nat = getattr(v, "news_national_count", 6)
        intl = getattr(v, "news_international_count", 2)
        min_nat = max(1, nat - 2) if nat > 2 else nat
        min_intl = max(1, intl - 1) if intl > 1 else intl
        return {
            "national": nat,
            "international": intl,
            "min_national": min_nat,
            "min_international": min_intl,
        }

    def _normalize_scenes(self, script: Script) -> None:
        """Normalize story parts cleanly without severing Hindi verbs or duplicating visuals."""
        lim = 10
        for s in script.scenes:
            # 1. Split overly long parts cleanly
            new_parts = []
            for pt in s.parts or []:
                words = (pt.get("say") or "").split()
                if len(words) <= lim:
                    if words:
                        new_parts.append(dict(pt, say=" ".join(words)))
                else:
                    for idx in range(0, len(words), lim):
                        chunk = words[idx : idx + lim]
                        if len(chunk) < 4 and new_parts:
                            new_parts[-1]["say"] = new_parts[-1]["say"] + " " + " ".join(chunk)
                        else:
                            new_parts.append(dict(pt, say=" ".join(chunk)))
            # 2. For non-today news stories, trim at sentence boundaries only if > 22 words
            if script.video_type == "news" and s.section != "today":
                total_words_all = sum(len(pt["say"].split()) for pt in new_parts)
                if total_words_all > 22:
                    all_w = " ".join(pt["say"] for pt in new_parts).split()
                    safe_text = _clean_complete_hindi_trim(all_w, 20)
                    new_parts = resplit_parts(new_parts, safe_text)
                if new_parts:
                    last_say = new_parts[-1]["say"].strip()
                    if last_say and last_say[-1] not in "।?!.":
                        new_parts[-1]["say"] = last_say.rstrip(",") + "।"
            # 3. For multi-part scenes, diversify part 1 search/visual if identical to part 0
            if len(new_parts) == 1:
                w = new_parts[0]["say"].split()
                if len(w) >= 8:
                    mid = len(w) // 2
                    base = new_parts[0]
                    alt_search = (base.get("search") or "").strip()
                    new_parts = [
                        dict(base, say=" ".join(w[:mid])),
                        dict(
                            base,
                            say=" ".join(w[mid:]),
                            entity="",  # force alternate context photo/video instead of repeating entity portrait
                            search=(f"{alt_search} india news scene".strip() if alt_search else ""),
                        ),
                    ]
            elif len(new_parts) >= 2:
                seen_s = {(new_parts[0].get("entity") or "").lower(), (new_parts[0].get("search") or "").lower()}
                for k in range(1, len(new_parts)):
                    ek = (new_parts[k].get("entity") or "").lower()
                    sk = (new_parts[k].get("search") or "").lower()
                    if ek and (ek, sk) == (
                        (new_parts[0].get("entity") or "").lower(),
                        (new_parts[0].get("search") or "").lower(),
                    ):
                        new_parts[k]["entity"] = ""
                    if sk and sk in seen_s:
                        new_parts[k]["search"] = f"{new_parts[k].get('search', '')} aftermath closeup".strip()
                    seen_s.add((new_parts[k].get("entity", "").lower(), new_parts[k].get("search", "").lower()))
            if new_parts:
                s.parts = new_parts
                s.narration = " ".join(pt["say"] for pt in new_parts if pt.get("say"))

    def fit_news(self, script: Script, max_w: int) -> None:
        """Ensure news stories fit within word limits by dropping surplus stories cleanly before tightening lines."""
        self._normalize_scenes(script)
        t = self._targets()
        need = {"national": t["min_national"], "international": t["min_international"]}

        def sec(s):
            return "international" if s.section == "international" else "national"

        # Stage 1: Drop surplus stories if count > min_keep (keeps complete sentences intact!)
        min_keep = need["national"] + need["international"]
        total_stories = sum(1 for s in script.scenes if s.section != "today")
        while script.word_count() > max_w and total_stories > min_keep:
            counts = {k: sum(1 for s in script.scenes if sec(s) == k) for k in need}
            cand = [
                s for s in script.scenes if counts[sec(s)] > need[sec(s)] and s.section != "today"
            ]
            if not cand:
                break
            victim = max(
                cand,
                key=lambda s: (
                    len(s.narration.split()) > 16,
                    sec(s) == "national",
                    len(s.narration.split()),
                    s.scene_number,
                ),
            )
            script.scenes.remove(victim)
            total_stories -= 1

        # Stage 2: Only tighten overly long non-today stories (> 14 words) if still over limit
        if script.word_count() > max_w:
            for s in script.scenes:
                words = s.narration.split()
                if len(words) > 14 and s.section != "today":
                    trimmed = _clean_complete_hindi_trim(words, 13)
                    s.narration = trimmed
                    if s.parts:
                        s.parts = resplit_parts(s.parts, trimmed)
        for i, s in enumerate(script.scenes, 1):
            s.scene_number = i

    def validate(self, script: Script, min_w: int, max_w: int) -> List[str]:
        problems = []
        if script.video_type == "news":
            t = self._targets()
            nat = [s for s in script.scenes if s.section not in ("international", "today")]
            intl = [s for s in script.scenes if s.section == "international"]
            # The message used to quote the TARGET (10) while the check used the MINIMUM (8), so a
            # perfectly valid script was rejected with a number it could never satisfy.
            if len(nat) < t["min_national"]:
                problems.append(f"only {len(nat)} national stories, need {t['min_national']}")
            if len(intl) < t["min_international"]:
                problems.append(
                    f"only {len(intl)} international stories, need {t['min_international']}"
                )
            # A 2-minute bulletin at a natural pace carries longer, clearer sentences than the old
            # 9-14-word rapid-fire format. These bounds sit just outside the writer's brief (16-24).
            short_lines = [s.scene_number for s in script.scenes if len(s.narration.split()) < 12]
            long_lines = [s.scene_number for s in script.scenes if len(s.narration.split()) > 30]
            if len(short_lines) > 3:
                problems.append(
                    f"stories {short_lines[:6]} are meaningless fragments: each must be a complete "
                    f"13-17 word story in 2 sentences (what happened + result)"
                )
            if len(long_lines) > 6:
                problems.append(f"stories {long_lines[:5]} too long: keep each story 13-17 words")
            labelled = [
                s.scene_number
                for s in script.scenes
                if re.match(r"^\s*[^\s,]{2,14}\s*(में|मोर्चे पर|जगत में)?\s*[,:]", s.narration)
            ]
            if len(labelled) > 3:
                problems.append(
                    f"stories {labelled[:5]} start with a topic label like 'खेल में,': remove labels, "
                    f"just say the news"
                )
            crime = [
                s.scene_number
                for s in script.scenes
                if "अपराध" in s.category or "क्राइम" in s.category
            ]
            if crime:
                problems.append(
                    f"stories {crime} are crime news: replace them with other important stories"
                )
            no_cat = [s.scene_number for s in script.scenes if not s.category]
            if len(no_cat) > 2:
                problems.append(f'stories {no_cat[:5]} missing "category" (Hindi section name)')
            today = [s for s in script.scenes if s.section == "today"]
            if not today and getattr(self, "require_today", False):
                problems.append(
                    'the bulletin must open with the "today" block (date + festival, rashifal, '
                    "trading) before the national/international sections"
                )
            elif today and len(" ".join(t.narration for t in today).split()) < 35:
                problems.append(
                    'the "today" opening block is too thin: date sentence + rashifal + the '
                    "biggest trading news, 55-75 words total"
                )
        few_parts = [s.scene_number for s in script.scenes if len(s.parts) < 2]
        if script.video_type != "news" and len(few_parts) > max(1, len(script.scenes) // 4):
            problems.append(
                f'scenes {few_parts[:6]} need 2-3 "parts" (small visual beats), each with its own visual'
            )
        lim = 12 if script.video_type == "news" else 11
        long_parts = [
            s.scene_number
            for s in script.scenes
            if any(len(p["say"].split()) > lim for p in s.parts)
        ]
        if len(long_parts) > max(1, len(script.scenes) // 4):
            problems.append(
                f"scenes {long_parts[:6]} have parts longer than 10 words: split into smaller parts"
            )
        if not script.title:
            problems.append("missing title")
        if len(script.hook.split()) < 4:
            problems.append("hook too short")
        if len(script.scenes) < 2:
            problems.append("fewer than 2 scenes")
        text = script.hook + " ".join(s.narration for s in script.scenes)
        if len(_DEVANAGARI.findall(text)) < len(text) * 0.4:
            problems.append("narration is not in Hindi (Devanagari)")
        wc = script.word_count()
        if wc < min_w * 0.8:
            problems.append(f"too short: {wc} words, need {min_w}-{max_w}")
        if wc > max_w * (1.25 if script.video_type == "news" else 1.1):
            problems.append(f"too long: {wc} words, need {min_w}-{max_w}")
        est = wc / WORDS_PER_SEC.get(script.video_type or "knowledge", 2.4)
        lo, hi = bounds(
            self.config.video, script.video_type or "knowledge", getattr(self, "targets", None)
        )
        if est > hi:
            problems.append(f"too long: about {est:.0f}s spoken, must be under {hi:.0f}s - shorten")
        elif est < lo:
            problems.append(f"too short: about {est:.0f}s spoken, must be at least {lo:.0f}s")
        if not script.sources:
            problems.append("no sources")
        return problems

    async def execute(self, **kwargs: Any) -> AgentResult:
        research_data = kwargs.get("research_data", {}) or {}
        prompt = kwargs.get("prompt_instructions", "")
        video_type = kwargs.get("video_type", "news")
        min_w = int(kwargs.get("min_words", 110))
        max_w = int(kwargs.get("max_words", 135))
        fallback_sources = research_data.get("sources", [])
        self.targets = kwargs.get("targets") or None
        # today's block is mandatory when the day facts were fetched (a dead panchang page must not block news)
        self.require_today = bool((research_data.get("daily") or {}).get("facts")) and not getattr(
            self.llm, "is_mock", False
        )

        if self.llm is None:
            return AgentResult(success=False, errors=["No LLM configured"])

        attempt_prompt = prompt
        last_problems: List[str] = []
        script = None
        for attempt in range(3):
            try:
                # the narration is the product: give it the best model first
                data = await self.llm.generate_json(attempt_prompt, SYSTEM_PROMPT, tier="quality")
            except Exception as exc:
                self.logger.error("Script generation failed: %s", exc)
                return AgentResult(success=False, errors=[str(exc)])
            script = parse_script(
                data, video_type, fallback_sources, research_data.get("items", [])
            )
            self._normalize_scenes(script)
            if (
                video_type == "news"
            ):  # trim to the quality-gate limit before judging (saves LLM retries)
                self.fit_news(
                    script,
                    int(bounds(self.config.video, "news", self.targets)[1] * WORDS_PER_SEC["news"]),
                )
            last_problems = self.validate(script, min_w, max_w)
            if not last_problems:
                break
            self.logger.warning("Script attempt %d rejected: %s", attempt + 1, last_problems)
            attempt_prompt = (
                prompt
                + "\n\nYOUR PREVIOUS ANSWER WAS REJECTED because: "
                + "; ".join(last_problems)
                + ". Fix these and return the full JSON again."
            )

        if script is not None and video_type == "news":
            # last resort: trim to the SAME limit the Quality Manager enforces
            lo, hi = bounds(self.config.video, "news", self.targets)
            self.fit_news(script, int(hi * WORDS_PER_SEC["news"]))
        hard = [p for p in last_problems if not p.startswith("too ")]
        if script is not None:
            est = estimate_seconds(self._as_dict(script, video_type))
            lo, hi = bounds(self.config.video, video_type, self.targets)
            if not lo <= est <= hi:  # same rule the Quality Manager applies
                hard.append(f"estimated {est:.0f}s outside {lo:.0f}-{hi:.0f}s")
        if script is None or hard or last_problems:
            if script is None or hard:
                return AgentResult(success=False, errors=hard or last_problems or ["no script"])
            self.logger.warning("Accepting script with soft issues: %s", last_problems)

        data = self._as_dict(script, video_type)
        script.total_duration = round(estimate_seconds(data), 1)
        data = self._as_dict(script, video_type)
        if video_type == "news":
            await self._best_hook(data)
        return AgentResult(
            success=True,
            data={"script": data, "llm": getattr(self.llm, "last_used", "")},
            metadata={"video_type": video_type},
        )

    async def _best_hook(self, data: dict) -> None:
        """Hook Agent: write 4 scroll-stopping hooks from the top stories, keep the best factual one."""
        scenes = [s for s in data.get("scenes", []) if s.get("section") != "today"][:5]
        if not scenes or self.llm is None:
            return
        lines = "\n".join(f"{i + 1}. {s.get('narration', '')}" for i, s in enumerate(scenes))
        prompt = (
            "You write the first 2 seconds of a Hindi TV-news YouTube Short. Stories (story 1 opens the video):\n"
            f"{lines}\n\nWrite 4 different Hindi hooks, 6-10 words each, about STORY 1 (or the most shocking of "
            "these), as a punchy claim or curiosity question. Use only facts written above. No greeting, no "
            "channel name, no 'आज की खबरें'. Then pick the best for curiosity + accuracy.\n"
            'Return JSON: {"hooks": ["...", "...", "...", "..."], "best": 0}'
        )
        try:
            res = await self.llm.generate_json(prompt)
            hooks = [
                h.strip() for h in (res.get("hooks") or []) if isinstance(h, str) and h.strip()
            ]
            best = int(res.get("best", 0) or 0)
            order = ([hooks[best]] if 0 <= best < len(hooks) else []) + hooks
            for h in order:
                n = len(h.split())
                if 5 <= n <= 12 and not re.search(r"नमस्कार|नमस्ते|स्वागत", h):
                    self.logger.info("Hook Agent picked: %s (from %d)", h, len(hooks))
                    data["hook"] = h
                    return
        except Exception as exc:
            self.logger.warning("Hook Agent skipped: %s", exc)

    def _as_dict(self, script: Script, video_type: str) -> dict:
        d = script.to_dict()
        d.setdefault("video_type", video_type)
        if video_type == "news" and self.targets:
            d["news_targets"] = self.targets
        return d

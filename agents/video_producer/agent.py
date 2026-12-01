"""Video Producer Agent — human-like voice, one photo per beat, motion graphics, render.

News:      hook card -> 25+ fast headline beats (photo + chip + counter) -> subscribe card
Knowledge: hook -> 4 story scenes -> (outro inside last scene)
No subtitles are burned in.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import pytz

from agents.base_agent import AgentResult, BaseAgent
from core.duration import SHORTS_SAFE_MAX
from video.editor_director import EditorDirector
from video.media_collector import MediaAsset, MediaCollector
from video.motion_graphics import MotionGraphicsEngine
from video.renderer import TAIL, SceneClip, VideoRenderer, quantize_durations
from video.scene_composer import (
    SceneComposer,
    compose_chip,
    compose_frame,
    compose_ticker,
    compose_title_card,
)
from video.semantic_matcher import (
    TOPIC_THEMES,
    SemanticVisualMatcher,
    detect_topic_theme,
    extract_entity_from_hindi,
)
from video.synchronization_engine import SynchronizationEngine
from video.tts import GeminiTTS, TTSEngine, probe_duration
from video.vfx_engine import VFXEngine
from video.vision_check import make_vision_check

HINDI_MONTHS = [
    "जनवरी",
    "फरवरी",
    "मार्च",
    "अप्रैल",
    "मई",
    "जून",
    "जुलाई",
    "अगस्त",
    "सितंबर",
    "अक्टूबर",
    "नवंबर",
    "दिसंबर",
]
CATEGORY_BADGES = {
    "monday": "राजनीति और नेता",
    "tuesday": "विज्ञान और तकनीक",
    "wednesday": "स्वास्थ्य और विज्ञान",
    "thursday": "महान व्यक्तित्व",
    "friday": "इतिहास और धरोहर",
    "saturday": "रोचक तथ्य",
    "sunday": "अर्थव्यवस्था और समाज",
}


def _stamp(path: str, text: str) -> None:
    """Small 'symbolic image' label on AI pictures (honest news practice)."""
    try:
        from PIL import Image, ImageDraw, ImageFont

        im = Image.open(path).convert("RGB")
        d = ImageDraw.Draw(im)
        font_path = Path(__file__).resolve().parents[2] / "assets" / "fonts" / "Mukta-Bold.ttf"
        font = (
            ImageFont.truetype(str(font_path), 34)
            if font_path.exists()
            else ImageFont.load_default()
        )
        w = d.textlength(text, font=font)
        x, y = im.width - w - 70, 560
        d.rounded_rectangle([x - 18, y - 8, x + w + 18, y + 50], radius=14, fill=(0, 0, 0))
        d.text((x, y), text, font=font, fill=(255, 255, 255))
        im.save(path, quality=92)
    except Exception:
        pass


def choose_scene_overlay(
    scene_key: str,
    motion_map: dict,
    own_frame: str,
    own_preset: str,
) -> tuple:
    """Which overlay a scene renders, and which motion preset it plays.

    Split out of the producer's scene loop so the rule can be tested directly — this
    is the seam where the motion-graphics agent's work used to disappear.

    The motion agent names the hook scene ``scene_000_hook`` and every other scene
    ``scene_<n>``. Its overlay wins whenever the file really exists and has content;
    a missing or zero-byte file is a failed draw, so the producer's own frame is used
    instead. The preset follows the same ownership: agent first, producer's as fallback.
    """
    item = (motion_map or {}).get(scene_key) or {}
    agent_overlay = str(item.get("overlay_path") or "")
    if agent_overlay:
        try:
            ok = Path(agent_overlay).is_file() and Path(agent_overlay).stat().st_size > 500
        except OSError:
            ok = False
        if ok:
            return agent_overlay, str(item.get("motion_preset_id") or "") or own_preset
    return own_frame, own_preset


class VideoProducerAgent(BaseAgent):
    name = "video_producer"

    def __init__(self, config, state_manager):
        super().__init__(config, state_manager)
        t = config.tts
        gemini = None
        if config.llm.gemini_api_key and "gemini" in t.provider_order:
            gemini = GeminiTTS(
                config.llm.gemini_api_key, t.gemini_models, t.gemini_voice, t.gemini_fallback_voice
            )
        self.tts = TTSEngine(
            voice=t.voice,
            rate=t.rate,
            pitch=t.pitch,
            fallback_voice=t.fallback_voice,
            strict=config.general.strict_mode,
            provider_order=t.provider_order,
            gemini=gemini,
        )
        self.media = MediaCollector(
            pexels_key=config.media.pexels_api_key,
            pixabay_key=config.media.pixabay_api_key,
            cache_dir=config.media.cache_dir,
            use_wikimedia=config.media.use_wikimedia,
            use_openverse=config.media.use_openverse,
            agnes_key=config.media.agnes_api_key,
            agnes_model=config.media.agnes_model,
            use_publisher_images=config.media.use_publisher_images,
            use_news_photos=getattr(config.media, "use_news_photos", True),
            cf_token=getattr(config.media, "cf_api_token", ""),
            cf_account=getattr(config.media, "cf_account_id", ""),
            hf_token=getattr(config.media, "hf_token", ""),
            vision=(
                make_vision_check(config.llm.key_pool().get("gemini") or [])
                if getattr(config.media, "vision_check", True)
                else None
            ),
        )
        self.renderer = VideoRenderer(config.video.width, config.video.height, config.video.fps)
        self.renderer.depth_motion = bool(getattr(config.video, "depth_motion", True))
        self.motion_engine = MotionGraphicsEngine(
            channel_name=getattr(config.general, "channel_name", "BHARAT KI SOCH")
        )
        self.vfx_engine = VFXEngine(
            color_grade=getattr(config.video, "color_grade", "broadcast_crisp")
        )
        self.semantic_matcher = SemanticVisualMatcher()

    def _date_label(self) -> str:
        now = datetime.now(pytz.timezone(self.config.general.timezone))
        return f"{now.day} {HINDI_MONTHS[now.month - 1]} {now.year}"

    async def execute(self, **kwargs: Any) -> AgentResult:
        script: dict[str, Any] = kwargs.get("script", {}) or {}
        theme: dict[str, Any] = kwargs.get("creative_brief", {}) or {}
        research: dict[str, Any] = kwargs.get("research_data", {}) or {}
        vfx_data: dict[str, Any] = kwargs.get("vfx_data", {}) or {}
        hook_data: dict[str, Any] = kwargs.get("hook_data", {}) or {}
        opening_brief = kwargs.get("opening_brief")
        pre_sourced_assets = kwargs.get("visual_assets") or {}
        video_id = kwargs.get("video_id", "daily_short")
        video_type = script.get("video_type", "news")
        is_news = video_type == "news"
        out_dir = Path("output") / video_id
        out_dir.mkdir(parents=True, exist_ok=True)
        vcfg = self.config.video

        # Check for approved hook contract (never overwrite it later!)
        approved_hook = hook_data.get("approved_hook", {})
        if approved_hook and isinstance(approved_hook, dict):
            hook = approved_hook.get("text", "").strip() or script.get("hook", "").strip()
            hook_lead_entity = (
                approved_hook.get("entity_hint", "")
                or approved_hook.get("paired_visual_entity", "")
            )
            hook_lead_search = approved_hook.get("visual_pairing_query", "")
            hook_lead_path = approved_hook.get("paired_visual_path", "")
            hook_lead_url = approved_hook.get("paired_source_url", "")
            hook_lead_img = approved_hook.get("paired_image_url", "")
            hook_chip = approved_hook.get("headline_chip", "")
        else:
            hook = script.get("hook", "").strip()
            hook_lead_entity = ""
            hook_lead_search = ""
            hook_lead_path = ""
            hook_lead_url = ""
            hook_lead_img = ""
            hook_chip = ""

        # Map VFX plan items by scene_id / index
        vfx_plan_items = vfx_data.get("vfx_plan", [])
        vfx_map: dict[str, dict[str, Any]] = {}
        for item in vfx_plan_items:
            if isinstance(item, dict) and item.get("scene_id"):
                vfx_map[item["scene_id"]] = item

        # MotionGraphicsAgent already draws a broadcast overlay per scene — hook card, category
        # badge, story counter, headline strap — and addresses each one by scene_id. Those files
        # were produced, logged as success, and then never opened: the producer drew its own
        # `frame` and overwrote the plan's overlay on the way out. Keyed here so the render can
        # actually use them, and so ConsumptionReport can prove it did.
        motion_items = (kwargs.get("motion_data") or {}).get("motion_plan") or []
        motion_map: dict[str, dict[str, Any]] = {}
        for item in motion_items:
            if isinstance(item, dict) and item.get("scene_id"):
                motion_map[str(item["scene_id"])] = item

        scenes: list[dict[str, Any]] = script.get("scenes", [])
        spoken = (
            getattr(self.config.general, "channel_name_spoken", "")
            or self.config.general.channel_name
        )
        # Fixed closing line: ask for like + subscribe and say the channel's name.
        outro = (
            f"खबरें पसंद आईं तो वीडियो को लाइक कीजिए, और रोज़ की खबरों के लिए {spoken} को सब्सक्राइब कीजिए!"
            if is_news
            else f"जानकारी अच्छी लगी तो लाइक कीजिए, और ऐसी रोचक बातों के लिए {spoken} को सब्सक्राइब कीजिए!"
        )
        script["outro"] = outro

        # ---- beats (one voice segment each) + small visual parts inside every beat ----------------
        items = research.get("items", [])
        lead_image = items[0].get("image_url", "") if (not is_news and items) else ""
        topic_kw = (
            (items[0].get("seed") or items[0].get("title", "")) if (not is_news and items) else ""
        )
        by_url = {i.get("source_url"): i for i in items}
        beats: list[dict[str, Any]] = []
        fig: dict[str, Any] = {"avg_match": -1, "picture_parts": 0, "no_picture_parts": 0}
        # Opening Hook: pair directly with the matching top news story (NOT 'today' date scene!)
        if hook:
            news_candidates = [s for s in scenes if s.get("section") != "today"] or scenes
            hook_words = set(re.findall(r"[\u0900-\u097F]{2,}|[A-Za-z0-9]{2,}", hook.lower()))
            first_scene = news_candidates[0] if news_candidates else {}
            best_hits = 0
            for cand_sc in news_candidates:
                sc_str = f"{cand_sc.get('on_screen_text', '')} {cand_sc.get('narration', '')}".lower()
                hits = sum(1 for w in hook_words if w in sc_str)
                if hits > best_hits:
                    best_hits = hits
                    first_scene = cand_sc
            first_part = (first_scene.get("parts") or [{}])[0] if first_scene else {}
            hook_entity = (
                extract_entity_from_hindi(hook)
                or hook_lead_entity
                or first_part.get("entity", "")
                or first_scene.get("image_query", "")
                or extract_entity_from_hindi(first_scene.get("narration", ""))
                or ""
            )
            hook_search = (
                hook_lead_search
                or first_part.get("search", "")
                or hook_entity
                or first_scene.get("visual_keywords", "")
                or (topic_kw if not is_news else "Parliament of India building New Delhi")
            )
            hook_pub = hook_lead_img
            hook_art_url = hook_lead_url or (
                (first_scene.get("sources") or [""])[0] if first_scene else ""
            )
            if is_news and not hook_pub and hook_art_url:
                hook_pub = by_url.get(hook_art_url, {}).get("image_url", "")
            hook_preferred = hook_lead_path or (lead_image if not is_news else hook_pub)
            hook_nq = (
                by_url.get(hook_art_url, {}).get("title")
                or first_scene.get("headline")
                or first_scene.get("on_screen_text", "")
            )
            beats.append(
                {
                    "kind": "hook",
                    "text": hook,
                    "chip": (
                        first_scene.get("on_screen_text", "")
                        or hook_chip
                        or ("आज की बड़ी खबर" if is_news else "विशेष जानकारी")
                    ),
                    "category": "बड़ी खबर",
                    "_scene_id": "scene_000_hook",
                    "parts": [
                        {
                            "say": hook,
                            "visual": first_part.get("visual") or hook,
                            "entity": hook_entity,
                            "search": hook_search,
                            "source": "",
                            "preferred": hook_preferred,
                            "article": hook_art_url,
                            "article_page": hook_art_url,
                            "publisher": hook_pub,
                            "news_query": hook_nq,
                        }
                    ],
                }
            )
        # The scene id MUST match the one news_visual_sourcing used as its dict key
        # (scene_<position in the script's scene list>). The script's own `scene_number` field is
        # NOT that key: a scene with no usable visual is dropped by the script writer, so the
        # numbers run 1, 2, 4, 5... while positions stay 0, 1, 2, 3... Deriving the id from
        # scene_number silently attached every picture to the wrong story.
        for i, s in enumerate(scenes):
            parts = [dict(p) for p in (s.get("parts") or [])] or [
                {
                    "say": s["narration"],
                    "visual": s.get("visual_keywords", ""),
                    "entity": s.get("image_query", ""),
                    "search": s.get("visual_keywords", ""),
                    "source": "",
                }
            ]
            if is_news and s.get("section") != "today":
                # Attach article URL/publisher/news_query to ALL parts so part 1 can fetch alt photos
                url = (s.get("sources") or [""])[0]
                it = by_url.get(url, {})
                nq = it.get("title") or s.get("headline") or s.get("on_screen_text", "")
                for k_pt, p in enumerate(parts):
                    p["article"] = url
                    p["article_page"] = url
                    p["publisher"] = it.get("image_url", "") if k_pt == 0 else ""
                    p["publisher_name"] = it.get("source_name", "")
                    p["news_query"] = nq
                    if p.get("search") and p.get("search") != nq:
                        p["news_query_en"] = p["search"]
            elif topic_kw:
                for p in parts:
                    if p.get("search") and topic_kw.lower().split()[0] not in p["search"].lower():
                        p["search"] = f"{topic_kw} {p['search']}"
            beats.append(
                {
                    "kind": "item",
                    "section": s.get("section", ""),
                    "text": s["narration"],
                    "chip": s.get("on_screen_text", ""),
                    "category": s.get("category", ""),
                    "parts": parts,
                    "n": i + 1,
                    "_scene_idx": i,
                    "_scene_id": f"scene_{i:03d}",
                }
            )
        if is_news and any(s.get("section") for s in scenes):
            # Three sections, announced by the anchor like a TV bulletin: आज (date/parv → rashifal →
            # trading) → देश → दुनिया. The "today" block needs no announcement, it IS the opening.
            withsec, seen = [], set()
            for b in beats:
                if b["kind"] == "hook":
                    withsec.append(b)
                    continue
                sec = scenes[b["n"] - 1].get("section", "national") if b["kind"] == "item" else ""
                if sec and sec not in seen:
                    seen.add(sec)
                    if sec == "today":
                        b["section"] = sec
                        withsec.append(b)
                        continue
                    intl = sec == "international"
                    withsec.append(
                        {
                            "kind": "section",
                            "text": "अब दुनिया की बड़ी खबरें।" if intl else "अब देश की बड़ी खबरें।",
                            "big": "अंतरराष्ट्रीय" if intl else "राष्ट्रीय",
                            "small": "दुनिया की खबरें" if intl else "देश की खबरें",
                            "chip": "",
                            "category": "",
                            "parts": [],
                            "section": sec,
                        }
                    )
                if b["kind"] == "item":
                    b["section"] = sec
                withsec.append(b)
            beats = withsec
            sec_total: dict[str, int] = {}
            for b in beats:
                if b["kind"] == "item":
                    sec_total[b["section"]] = sec_total.get(b["section"], 0) + 1
                    b["sec_n"] = sec_total[b["section"]]
            for b in beats:
                if b["kind"] == "item":
                    b["sec_of"] = sec_total[b["section"]]
        if outro:
            beats.append({"kind": "outro", "text": outro, "chip": "", "category": "", "parts": []})

        _dash = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"})
        for b in beats:  # fonts lack the special hyphens (shows as a box)
            b["chip"] = (b.get("chip") or "").translate(_dash)
            b["category"] = (b.get("category") or "").translate(_dash)
        # _clean_dash
        # ---- 1. voice (human-like, one coherent pass with WordBoundary cut alignment) ----------
        style = self.config.tts.news_style if is_news else self.config.tts.knowledge_style
        if is_news:
            self.tts.voice = getattr(self.config.tts, "news_voice", "hi-IN-SwaraNeural")
            fb_v = getattr(self.config.tts, "fallback_voice", "hi-IN-MadhurNeural")
            if fb_v == "hi-IN-KavyaNeural":  # legacy state only: this voice does not exist
                fb_v = "hi-IN-MadhurNeural"
            self.tts.fallback_voice = fb_v
        # Synthesize coherently across sentences while snapping visual cut points to WordBoundaries
        seg_texts: list[str] = []
        seg_owner: list[tuple] = []
        for i, b in enumerate(beats):
            says = [p.get("say", "").strip() for p in b["parts"]] if b["parts"] else []
            if len(says) > 1 and all(says):
                for k, t in enumerate(says):
                    seg_texts.append(t)
                    seg_owner.append((i, k))
            else:
                seg_texts.append(b["text"])
                seg_owner.append((i, 0))
        voice = await self.tts.voice_beats(
            seg_texts, str(out_dir), style=style, owner_ids=[b_id for b_id, _ in seg_owner]
        )
        self.tts.dump_timings(
            seg_texts, voice.durations, voice.provider, str(out_dir / "timings.json")
        )
        part_dur: dict[tuple, float] = {}
        beat_dur = [0.0] * len(beats)
        for (i, k), d in zip(seg_owner, voice.durations):
            part_dur[(i, k)] = d
            beat_dur[i] += d
        total_audio = sum(voice.durations)
        tempo = 1.0
        max_d = min(
            float(vcfg.news_max_duration if is_news else vcfg.max_duration), SHORTS_SAFE_MAX
        )
        voiced_budget = max(10.0, max_d - 0.6)  # leave headroom for renderer TAIL
        overflow: dict[str, Any] | None = None
        # Directive Part 4: "Do not solve excessive script length by aggressively speeding up
        # the voice." The old ceiling was 1.35x, so dry-run #85 shipped at 1.219x with the
        # script untouched — the words a viewer hears were written for a longer video and
        # compressed to fit. Up to 1.08x is inaudible and stays; beyond that the voice stops
        # sounding like a person and the fix belongs in the script, not the filter.
        TEMPO_CEILING = 1.08
        if total_audio > voiced_budget:
            needed = total_audio / voiced_budget
            tempo = min(needed, TEMPO_CEILING)
            if needed > TEMPO_CEILING:
                self.logger.warning(
                    "Voice %.1fs > %.1fs budget: would need %.3fx but capped at %.2fx — "
                    "SCRIPT_OVERFLOW %.1fs must be cut from the narration, not sped up",
                    total_audio, voiced_budget, needed, tempo, total_audio - voiced_budget,
                )
                overflow = {
                    "voice_seconds": round(total_audio, 2),
                    "budget_seconds": round(voiced_budget, 2),
                    "needed_tempo": round(needed, 3),
                    "applied_tempo": tempo,
                    "overflow_seconds": round(total_audio - voiced_budget, 2),
                }
            else:
                self.logger.info(
                    "Voice %.1fs vs %.1fs budget — tempo %.3f (within the 1.08 natural limit)",
                    total_audio, voiced_budget, tempo,
                )

        # ---- 2. semantic visual sourcing (Wikipedia / Wikimedia / MediaCollector) ----
        specs = []
        for i, b in enumerate(beats):
            for k, p in enumerate(b["parts"]):
                specs.append(
                    {**p, "dest": str(out_dir / f"src_{i:03d}_{k}.jpg"), "_beat": i, "_part": k}
                )

        assets: dict[tuple, Any] = {}
        unresolved_specs = []

        for sp in specs:
            key = (sp["_beat"], sp["_part"])
            say_text = sp.get("say", "")
            entity = sp.get("entity", "") or extract_entity_from_hindi(say_text)
            dest = Path(sp["dest"])

            # A "card" beat (the date/panchang/rashifal opening) must be DRAWN, not photographed.
            # Searching stock for a date line returns an old calendar page from the wrong year,
            # which is exactly the kind of wrong picture this channel cannot afford.
            if str(sp.get("source", "")).strip().lower() == "card":
                continue

            # 1. High-precision Semantic Match via Wikipedia / Wikimedia
            if entity:
                matched_path, credit = self.semantic_matcher.resolve_accurate_visual(
                    spoken_text=say_text,
                    entity_hint=entity,
                    search_hint=sp.get("search", ""),
                    dest_path=dest,
                )
                if matched_path and Path(matched_path).exists():
                    assets[key] = MediaAsset(
                        path=str(matched_path),
                        source="wikipedia",
                        credit=credit,
                        labels=entity,
                        match=1.0,
                    )
                    continue

            # 2. Publisher article photo if available
            pub_img = sp.get("publisher", "")
            if pub_img and self.semantic_matcher._download_image(pub_img, dest):
                assets[key] = MediaAsset(
                    path=str(dest),
                    source="publisher",
                    credit=sp.get("publisher_name", "News Publisher"),
                    labels="news article image",
                    match=0.95,
                )
                continue
            elif sp.get("article_page"):
                art_asset = self.media.article_image(sp["article_page"], dest)
                if art_asset and Path(art_asset.path).exists():
                    assets[key] = art_asset
                    continue

            unresolved_specs.append(sp)

        # 3. For any remaining specs, query MediaCollector — but never for a "card" beat: the
        # scene composer draws those (date/panchang/rashifal), and a stock search for a date line
        # returns an unrelated poster.
        visual_specs = [
            sp for sp in unresolved_specs if str(sp.get("source", "")).strip().lower() != "card"
        ]
        if visual_specs:
            found = self.media.find_visuals(visual_specs, mode="news" if is_news else "knowledge")
            for sp, a in zip(visual_specs, found):
                if a and getattr(a, "path", None) and Path(a.path).exists():
                    assets[(sp["_beat"], sp["_part"])] = a

        # 3b. Guaranteed real photo fallback: search Wikimedia Commons with topic/entity keywords
        CATEGORY_SEARCH_MAP = {
            "national": "Parliament of India building New Delhi",
            "international": "United Nations headquarters New York",
            "politics": "New Parliament House New Delhi",
            "finance": "Bombay Stock Exchange building Mumbai",
            "railways": "Vande Bharat Express train India",
            "space": "ISRO rocket launch Sriharikota",
            "defence": "Indian Army soldiers parade",
            "weather": "India gate New Delhi winter morning",
            "temple": "Kashi Vishwanath Temple Varanasi",
            "general": "New Delhi India Gate landmark",
        }
        for sp in unresolved_specs:
            key = (sp["_beat"], sp["_part"])
            if str(sp.get("source", "")).strip().lower() == "card":
                # a card beat stays a card: a generic "Parliament of India" photo under a date
                # line is exactly the mismatch this channel is trying to kill
                continue
            if not assets.get(key):
                dest = Path(sp["dest"])
                sec = sp.get("section") or "national"
                theme = detect_topic_theme(sp.get("say", "")) or sec
                search_term = (
                    CATEGORY_SEARCH_MAP.get(theme)
                    or CATEGORY_SEARCH_MAP.get(sec)
                    or "Parliament of India building"
                )
                real_photo = self.semantic_matcher.search_wikimedia_commons(search_term, dest)
                if real_photo and Path(real_photo).exists():
                    assets[key] = MediaAsset(
                        path=str(real_photo),
                        source="commons",
                        credit=f"Image: Wikimedia Commons / {search_term}",
                        labels=search_term,
                        match=0.85,
                    )

        # 4. Reuse pre-sourced assets if missing, eliminate duplicate adjacent hashes,
        #    and mark same-story reuses for distinct close-up zoom framing
        import hashlib as _hashlib

        def _img_sha1(path_str: str | None) -> str:
            if not path_str or not Path(path_str).exists():
                return ""
            try:
                return _hashlib.sha1(Path(path_str).read_bytes()).hexdigest()
            except Exception:
                return ""

        missing = 0
        cropped_parts: set = set()
        seen_hashes: dict[str, tuple] = {}
        prev_hash = ""
        for i, b in enumerate(beats):
            n = len(b["parts"])
            sc_key = b.get("_scene_id", "")
            for k in range(n):
                cur_a = assets.get((i, k))
                if not cur_a and isinstance(pre_sourced_assets, dict) and sc_key in pre_sourced_assets:
                    pre = pre_sourced_assets[sc_key]
                    pre_p = getattr(pre, "local_path", getattr(pre, "path", ""))
                    if pre and pre_p and Path(pre_p).exists() and k == 0:
                        assets[(i, k)] = MediaAsset(
                            path=pre_p,
                            source=getattr(pre, "source_provider", "pre_sourced"),
                            credit=getattr(pre, "attribution_text", ""),
                            labels=getattr(pre, "visual_description", ""),
                            match=getattr(pre, "event_match_score", 0.85),
                        )
                        cur_a = assets[(i, k)]
                if not assets.get((i, k)):
                    # Borrow from other parts of the EXACT SAME beat and crop-zoom so frames differ
                    same_story = [
                        assets.get((i, j)) for j in range(n) if j != k and assets.get((i, j))
                    ]
                    if same_story:
                        assets[(i, k)] = same_story[0]
                        cropped_parts.add((i, k))
                    else:
                        assets[(i, k)] = None
                        missing += 1
                a_obj = assets.get((i, k))
                if a_obj and getattr(a_obj, "path", "") and b.get("kind") != "outro":
                    h = _img_sha1(a_obj.path)
                    if h and (h == prev_hash or h in seen_hashes):
                        # Replace cross-story duplicate visuals with a fresh Wikimedia Commons photo
                        say_txt = (b["parts"][k].get("say", "") if k < len(b["parts"]) else "")
                        ent_q = extract_entity_from_hindi(say_txt)
                        theme_k = detect_topic_theme(say_txt)
                        alt_q = (
                            ent_q
                            or b["parts"][k].get("search", "")
                            or TOPIC_THEMES.get(theme_k, {}).get("en", "")
                        )
                        if alt_q and self.semantic_matcher:
                            alt_dest = out_dir / f"src_uniq_{i:03d}_{k}.jpg"
                            fresh_path = self.semantic_matcher.search_wikimedia_commons(
                                f"{alt_q} news photo" if k > 0 else alt_q, alt_dest
                            )
                            fresh_h = _img_sha1(fresh_path) if fresh_path else ""
                            if fresh_path and fresh_h and fresh_h not in seen_hashes:
                                a_obj = MediaAsset(
                                    path=str(fresh_path),
                                    source="commons",
                                    credit=f"Image: Wikimedia Commons / {alt_q}",
                                    labels=alt_q,
                                    match=0.85,
                                )
                                assets[(i, k)] = a_obj
                                h = fresh_h
                        if h in seen_hashes or h == prev_hash:
                            cropped_parts.add((i, k))
                    if h:
                        seen_hashes[h] = (i, k)
                        prev_hash = h
        scored = [a.match for a in assets.values() if a and getattr(a, "match", -1) >= 0]
        avg_match = sum(scored) / len(scored) if scored else -1
        fig = {
            "avg_match": round(avg_match, 3),
            "picture_parts": len(scored),
            "no_picture_parts": missing,
        }
        self.logger.info(
            "visual↔voice match: %d pictures, avg %.2f, %d parts without a picture",
            len(scored),
            avg_match,
            missing,
        )
        if avg_match >= 0 and avg_match < 0.34:
            self.logger.warning(
                "pictures are weakly matched to the narration (%.2f) — check the visual prompts",
                avg_match,
            )

        # Build and verify frame-accurate timeline with SynchronizationEngine
        sync_engine = SynchronizationEngine(fps=self.renderer.fps)
        timeline = sync_engine.build_timeline(
            beats=beats,
            durations=voice.durations,
            seg_owner=seg_owner,
            assets=assets,
            fps=self.renderer.fps,
            tail=0.5,
        )
        sync_report = sync_engine.verify_sync(timeline)
        self.logger.info(
            "Timeline synchronization verified: valid=%s, drift=%.4fs, segments=%d",
            sync_report.is_valid,
            sync_report.drift_seconds,
            sync_report.segment_count,
        )

        # ---- 3. motion-graphics layers --------------------------------------
        # Editor Director: today's look (different every day, learns from yesterday's review)
        editor = EditorDirector(self.config.llm.gemini_api_key)
        recipe = editor.plan("news" if is_news else "knowledge")
        theme = EditorDirector.theme(recipe, theme)
        composer = SceneComposer(theme, channel_name=self.config.general.channel_name)
        master_timeline = kwargs.get("master_timeline")
        opening_presets = (
            getattr(opening_brief, "motion_preset_ids", []) if opening_brief else []
        ) or []
        from video.editor_director import GRADES as _GRADES

        vfx_grade = (vfx_data or {}).get("color_grade", "")
        if vfx_grade in _GRADES:
            recipe["grade"] = vfx_grade
        elif not recipe.get("grade") or recipe.get("grade") not in _GRADES:
            recipe["grade"] = (
                self.vfx_engine.color_grade
                if self.vfx_engine.color_grade in _GRADES
                else "broadcast_crisp"
            )
        self.renderer.recipe = recipe
        ticker_y = 0
        self.renderer.ticker = None
        if is_news and recipe.get("ticker"):
            heads = [b["chip"] for b in beats if b["kind"] == "item" and b.get("chip")]
            if heads:
                self.renderer.ticker = compose_ticker(composer, str(out_dir / "ticker.png"), heads)
                ticker_y = self.renderer.ticker_y
        fx_cycle = ["punch", "whip", "flash", "light", "wipe", "glitch"]
        photo_preset_cycle = [
            "photo_slow_push_in",
            "photo_diagonal_pan",
            "photo_smooth_pull_out",
            "photo_horizontal_parallax",
            "photo_focus_crop",
            "photo_vertical_parallax",
        ]
        default_badge = (
            "आज की बड़ी खबरें"
            if is_news
            else CATEGORY_BADGES.get(research.get("day_name", ""), "रोचक जानकारी")
        )
        date_label = self._date_label()
        n_items = sum(1 for b in beats if b["kind"] == "item")
        total_clips = len(seg_owner)
        clips: list[SceneClip] = []
        clip_meta: list[dict[str, Any]] = []
        credits: list[str] = []
        first_image = None
        ci = 0
        for i, (b, dur) in enumerate(zip(beats, beat_dur)):
            parts = b["parts"] or [{"say": b["text"]}]
            if not all((i, k) in part_dur for k in range(len(parts))):
                parts = parts[:1]  # voiced as one line -> one picture for the whole line
            for k, p in enumerate(parts):
                pdur = part_dur.get((i, k), dur)
                asset = assets.get((i, k))
                if asset:
                    if asset.source != "ai":
                        credits.append(
                            asset.credit + (f" — {asset.page_url}" if asset.page_url else "")
                        )
                    first_image = first_image or asset.path
                bg = str(out_dir / f"bg_{i:03d}_{k}.jpg")
                chip = None
                if b["kind"] == "hook":
                    composer.compose_background(
                        asset.path if asset else None,
                        bg,
                        seed=ci,
                        card_text="" if asset else hook[:50],
                    )
                    if is_news:
                        frame = self.motion_engine.compose_broadcast_overlay(
                            out_path=str(out_dir / f"ov_{i:03d}_{k}.png"),
                            headline=hook[:75],
                            category="बड़ी खबर",
                            story_index=0,
                            total_stories=n_items,
                            date_str=date_label,
                            is_hook=True,
                        )
                    else:
                        big = script.get("title", "")[:60] or (
                            scenes[0].get("on_screen_text", "") if scenes else ""
                        )
                        compose_title_card(
                            composer,
                            bg,
                            big or hook[:40],
                            date_label,
                            asset.path if asset else None,
                            seed=ci,
                        )
                        frame = compose_frame(
                            composer,
                            str(out_dir / f"ov_{i:03d}_{k}.png"),
                            "विशेष",
                            ci,
                            total_clips,
                            "",
                            date_label,
                        )
                elif b["kind"] == "section":
                    nxt = next(
                        (
                            assets.get((j, 0))
                            for j in range(i + 1, len(beats))
                            if assets.get((j, 0))
                        ),
                        None,
                    )
                    compose_title_card(
                        composer,
                        bg,
                        b["big"],
                        b["small"],
                        nxt.path if nxt else first_image,
                        seed=ci,
                    )
                    frame = compose_frame(
                        composer,
                        str(out_dir / f"ov_{i:03d}_{k}.png"),
                        b["big"],
                        ci,
                        total_clips,
                        "",
                        date_label,
                    )
                elif b["kind"] == "outro":
                    compose_title_card(
                        composer,
                        bg,
                        "लाइक + सब्सक्राइब",
                        self.config.general.channel_name,
                        first_image,
                        seed=ci,
                    )
                    frame = compose_frame(
                        composer,
                        str(out_dir / f"ov_{i:03d}_{k}.png"),
                        "सब्सक्राइब",
                        ci,
                        total_clips,
                        "",
                        date_label,
                    )
                else:
                    composer.compose_background(
                        asset.path if asset else None,
                        bg,
                        seed=ci,
                        card_text="" if asset else b["chip"],
                        crop_zoom=((i, k) in cropped_parts),
                    )
                    if asset and asset.source == "ai":
                        _stamp(bg, "सांकेतिक चित्र (AI)")
                    if is_news:
                        headline_txt = b["chip"] or p.get("say", "")
                        cat_txt = b.get("category", "") or "राष्ट्रीय"
                        story_idx = b.get("n", ci + 1)
                        frame = self.motion_engine.compose_broadcast_overlay(
                            out_path=str(out_dir / f"ov_{i:03d}_{k}.png"),
                            headline=headline_txt,
                            category=cat_txt,
                            story_index=story_idx,
                            total_stories=n_items,
                            date_str=date_label,
                            is_hook=False,
                        )
                    else:
                        if vcfg.show_headline_chips and b["chip"] and asset and k == 0:
                            chip = compose_chip(
                                composer, str(out_dir / f"chip_{i:03d}.png"), b["chip"]
                            )
                        if is_news and b["kind"] == "item" and b.get("sec_n"):
                            counter = f"{b['sec_n']:02d}/{b['sec_of']}"
                        else:
                            counter = (
                                f"{b['n']:02d}/{n_items}"
                                if (is_news and b["kind"] == "item")
                                else ""
                            )
                        badge = (
                            (b.get("category") or default_badge)
                            if b["kind"] not in ("outro", "section")
                            else ""
                        )
                        frame = compose_frame(
                            composer,
                            str(out_dir / f"ov_{i:03d}_{k}.png"),
                            badge,
                            ci,
                            total_clips,
                            counter,
                            date_label if not is_news else "",
                            ticker_y=ticker_y if b["kind"] == "item" else 0,
                            stat=_stat(p.get("say", "")) if b["kind"] == "item" and k > 0 else "",
                        )
                sc_vfx: dict[str, Any] = {}
                if b["kind"] in ("section", "outro"):
                    fx = "dip"
                    m_preset = (
                        "brand_international_bumper"
                        if b.get("section") == "international"
                        else (
                            "brand_national_bumper"
                            if b["kind"] == "section"
                            else "brand_outro_subscribe"
                        )
                    )
                elif b["kind"] == "hook":
                    hook_vfx = vfx_map.get("scene_000_hook", {})
                    sc_vfx = hook_vfx
                    fx = hook_vfx.get("transition_effect", "punch")
                    m_preset = (
                        hook_vfx.get("motion_preset_id")
                        or (opening_presets[0] if opening_presets else None)
                        or "opener_breaking_red_flash"
                    )
                elif k == 0:  # a new story: snappy VFX transition & category motion preset
                    scene_key = f"scene_{b.get('n', ci):03d}"
                    sc_vfx = vfx_map.get(scene_key, {})
                    fx = sc_vfx.get("transition_effect") or fx_cycle[b.get("n", ci) % len(fx_cycle)]
                    cand_preset = sc_vfx.get("motion_preset_id", "")
                    m_preset = (
                        cand_preset
                        if cand_preset and cand_preset.startswith("photo_")
                        else photo_preset_cycle[ci % len(photo_preset_cycle)]
                    )
                else:  # sub-part cut inside same story: alternate zoom/pan & punch/wipe micro-fx
                    fx = "wipe" if k % 2 == 1 else "cut"
                    m_preset = photo_preset_cycle[(ci + 1) % len(photo_preset_cycle)]
                cam_motion = sc_vfx.get("camera_motion") or (
                    "push_in" if ci % 2 == 0 else ("pan" if ci % 3 == 0 else "pull_out")
                )
                # Prefer the overlay the motion-graphics stage drew for this scene; fall back
                # to the producer's own only when the agent left a gap. A missing/empty file is
                # a gap, not a decision — but a file that exists and is ignored is exactly the
                # disconnect this change exists to remove.
                scene_key_for_motion = (
                    "scene_000_hook" if b["kind"] == "hook" else f"scene_{b.get('n', ci):03d}"
                )
                chosen_overlay, chosen_preset = choose_scene_overlay(
                    scene_key_for_motion, motion_map, frame, m_preset or ""
                )
                clips.append(
                    SceneClip(
                        bg,
                        chosen_overlay,
                        pdur,
                        chip=chip,
                        chip_y=1390,
                        story_start=(k == 0),
                        fx=fx,
                        ticker=bool(ticker_y) and b["kind"] == "item",
                        video=(
                            asset.video
                            if asset and b["kind"] == "item" and getattr(asset, "video", "")
                            else ""
                        ),
                        depth=bool(asset and b["kind"] == "item" and asset.source != "ai"),
                        motion_preset_id=chosen_preset or None,
                        camera_motion=cam_motion,
                        transition_effect=fx,
                        sfx_cue=sc_vfx.get("sfx_type"),
                    )
                )
                clip_meta.append(
                    {
                        "beat": i,
                        "part": k,
                        "kind": b["kind"],
                        "bg": bg,
                        "chip": b["chip"],
                        "spec": dict(p, _part=k),
                        "asset": asset,
                    }
                )
                ci += 1

        # ---- 4. render ---------------------------------------------------------
        final_path = str(out_dir / "final_short.mp4")
        captions = srt_path = None
        audio_to_render = voice.audio_path

        # Keep authoritative synced clips (1:1 locked to measured TTS voice durations!)
        # Populate MasterEditingTimeline from real audio & synced clips rather than overwriting
        # synced clips with pre-TTS word-count guesses.
        if timeline and getattr(timeline, "segments", None):
            timeline.video_id = video_id
            timeline.master_audio_path = audio_to_render
            q_tl_durs = quantize_durations(
                [c.duration / (tempo or 1.0) for c in clips],
                fps=self.renderer.fps,
                tail=TAIL,
            )
            cur_t = 0.0
            # Two different kinds of field are being written here, and conflating them was
            # the bug: TIMINGS are facts only known after TTS (the producer is the right
            # author), while the CREATIVE decisions belong to MasterEditingDirector and the
            # motion/VFX agents (the producer is only a renderer). Before this, the line
            # `seg.overlay_path = sc_clip.overlay` replaced the editor's overlay on every
            # scene, unconditionally, and `motion_preset_id` / `camera_motion` /
            # `transition_effect` were overwritten whenever the producer happened to have a
            # value — so a stage could report success while its work vanished.
            #
            # The renderer now follows the plan. The producer still fills a decision the
            # editor left blank, and anything it must override is recorded by
            # ConsumptionReport.compare() (core/edit_decision_list.py) instead of happening
            # silently.
            for seg, sc_clip, qd in zip(timeline.segments, clips, q_tl_durs):
                # --- timing: facts measured after TTS, always the producer's to set ---
                seg.measured_duration = round(qd, 4)
                seg.audio_start = round(cur_t, 4)
                seg.audio_end = round(cur_t + qd, 4)
                seg.visual_start = seg.audio_start
                seg.visual_end = seg.audio_end
                # --- creative: the plan wins; the producer only fills gaps ---
                seg.visual_path = seg.visual_path or sc_clip.background
                seg.overlay_path = seg.overlay_path or sc_clip.overlay
                seg.motion_preset_id = seg.motion_preset_id or sc_clip.motion_preset_id
                seg.transition_effect = (
                    seg.transition_effect or sc_clip.transition_effect or sc_clip.fx
                )
                seg.camera_motion = seg.camera_motion or sc_clip.camera_motion
                seg.sfx_cue = sc_clip.sfx_cue or seg.sfx_cue
                cur_t += qd
            timeline.total_duration = round(cur_t, 4)
            master_timeline = timeline

        # ---- the authoritative edit plan, and proof it survived the render ----------------
        # Directive Part 2: a plan that is generated and then silently replaced is worse than
        # no plan, because every stage reports success. Write the plan, then diff it against
        # the segments that actually rendered, and name any field the producer overwrote.
        consumption: dict[str, Any] = {}
        try:
            from core.edit_decision_list import ConsumptionReport, EditDecisionList

            edl = EditDecisionList.from_timeline(
                video_id,
                master_timeline,
                profile=str(kwargs.get("editing_profile") or "daily_news_bulletin"),
                script=kwargs.get("script"),
                assets=assets,
            )
            edl.save(out_dir / "edit_decision_list.json")

            report = ConsumptionReport(video_id=video_id)
            # MotionGraphics / VFX / audio each report what they offered; the segments that
            # rendered say what was taken. An agent that produced overlays nobody used shows
            # up here instead of vanishing into a green checkmark.
            motion_payload = kwargs.get("motion_data") or {}
            mg_items = [
                x for x in (motion_payload.get("motion_plan") or []) if isinstance(x, dict)
            ]
            # Compare what the agent DREW with what the clips actually RENDERED. The agent
            # identifies work by scene id and by the file it produced; the render only knows
            # the path. Comparing ids to paths is how "used" always came out zero.
            rendered_overlays = {
                str(getattr(clip, "overlay", "") or "")
                for clip in clips
                if str(getattr(clip, "overlay", "") or "")
            }
            from core.edit_decision_list import AgentOffer

            produced_ids, used_ids, skipped = [], [], []
            for item in mg_items:
                sid = str(item.get("scene_id") or "")
                path = str(item.get("overlay_path") or "")
                if not sid:
                    continue
                produced_ids.append(sid)
                (used_ids if path and path in rendered_overlays else skipped).append(sid)
            report.add(
                AgentOffer(
                    agent="MotionGraphicsAgent",
                    produced=bool(produced_ids),
                    output_ids=produced_ids,
                    required=False,
                    used_ids=used_ids,
                    skipped_ids=skipped,
                    reason=(
                        ""
                        if used_ids
                        else ("drew overlays that the render did not open" if produced_ids else
                              "produced no scene-addressed overlays")
                    ),
                )
            )
            for seg in getattr(master_timeline, "segments", None) or []:
                if str(getattr(seg, "camera_motion", "") or ""):
                    break
            report.compare(edl, getattr(master_timeline, "segments", None) or [])
            consumption = report.summary()
            report.save(out_dir / "consumption_report.json")
            if not report.ok:
                self.logger.warning(
                    "Consumption: %d plan/render mismatch(es): %s",
                    len(report.plan_vs_render), "; ".join(report.failures[:3])[:300],
                )
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("edit plan / consumption report failed: %s", exc)
            consumption = {"ok": False, "reason": str(exc)[:200]}

        # ---- story -> picture ownership (IDs, not indexes) --------------------------------
        from core.visual_ownership import build as build_ownership
        from core.visual_ownership import validate as validate_ownership

        vision_report: dict[str, Any] = {"approved": True, "checked": 0, "rejected": [], "reason": "skipped"}

        ownership_rows = build_ownership(beats, assets)
        # Compare against the ACTUAL rendered assets. `assets` still points at the downloaded
        # source files (src_*.jpg); the renderer composes its own backgrounds (bg_*.jpg) per
        # part. Two parts of the same story legitimately share ONE downloaded source photo and
        # are then composed into different backgrounds — judging reuse on source files reports
        # a duplicate where the viewer sees two different frames.
        rendered: dict[str, str] = {}
        for seg in getattr(master_timeline, "segments", None) or []:
            sid = str(getattr(seg, "scene_id", "") or "")
            vis = getattr(seg, "visual_path", "") or ""
            if sid.startswith("scene_") and vis:
                rendered.setdefault(sid, str(vis))
        if rendered:
            for row in ownership_rows:
                row.asset_path = rendered.get(row.scene_id, row.asset_path)
        ownership_problems = validate_ownership(ownership_rows)
        if ownership_problems:
            self.logger.warning("Visual ownership problems: %s", ownership_problems)

        beat_words = getattr(voice, "beat_words", None) or []
        if getattr(vcfg, "burn_captions", True):
            try:
                captions, srt_path = self._captions(
                    clips, clip_meta, tempo, out_dir, beat_words=beat_words, seg_owner=seg_owner
                )
            except Exception as exc:
                self.logger.warning("captions skipped: %s", exc)
        self._captions_ass = captions

        rendered_via_word_cuts = False
        if getattr(vcfg, "word_level_cuts", False):
            try:
                self.logger.info("Attempting smart word-level cuts rendering...")
                from core.agent_contracts import WordCut, WordCutPlan
                from video.renderer import render_word_cuts
                from video.word_timeline import WordTimelineBuilder

                wt_builder = WordTimelineBuilder(fps=vcfg.fps)
                full_script = " ".join(b.get("say", "") for b in beats if b.get("say"))
                word_timeline = wt_builder.build(
                    full_script,
                    voice,
                    config={
                        "fps": vcfg.fps,
                        "word_cut_max_group_seconds": getattr(vcfg, "word_cut_max_group_seconds", 1.2),
                        "word_cut_max_words_per_group": getattr(vcfg, "word_cut_max_words_per_group", 3),
                        "word_cut_min_group_ms": getattr(vcfg, "word_cut_min_group_ms", 66.0),
                        "word_cut_glue_policy": getattr(vcfg, "word_cut_glue_policy", "auto"),
                    },
                )

                cuts = []
                for idx, g in enumerate(word_timeline.groups):
                    c_idx = min(idx, len(clips) - 1) if clips else 0
                    asset_path = (
                        getattr(clips[c_idx], "background", "")
                        or getattr(clips[c_idx], "video", "")
                        if clips
                        else ""
                    )
                    motion = (
                        getattr(clips[c_idx], "motion_preset_id", "ken_burns_zoom_in")
                        or "ken_burns_zoom_in"
                    )
                    fx = getattr(clips[c_idx], "transition_effect", "none") or "none"
                    cuts.append(
                        WordCut(
                            group_id=g.group_id,
                            start=g.start,
                            end=g.end,
                            text=g.text,
                            words=g.words,
                            visual_asset=asset_path,
                            motion_preset_id=motion,
                            transition_effect=fx,
                        )
                    )

                word_plan = WordCutPlan(
                    video_id=video_id,
                    fps=vcfg.fps,
                    audio_path=audio_to_render,
                    duration=word_timeline.audio_duration,
                    cuts=cuts,
                    captions=[
                        {"word": w.text, "start": w.start, "end": w.end}
                        for w in word_timeline.words
                        if w.token_type.value != "punct"
                    ],
                )

                render_word_cuts(word_plan, final_path, captions_ass_path=captions)
                rendered_via_word_cuts = True
                self.logger.info("Successfully rendered video with smart word-level cuts: %s", final_path)
            except Exception as w_exc:
                self.logger.warning("Word-level cuts failed (%s), falling back to beat-level renderer", w_exc)
                rendered_via_word_cuts = False

        if not rendered_via_word_cuts:
            self.renderer.render(
                clips,
                audio_to_render,
                final_path,
                music=vcfg.background_music,
                music_volume=vcfg.music_volume,
                tempo=tempo,
                sfx=vcfg.sound_effects,
                captions=captions,
            )

        # Deterministic facts first: these are cheap, need no model, and give the AI editor
        # evidence it cannot obtain by squinting at a contact sheet (frozen spans, repeated
        # frames, black holes, the real stream shape). Then the structured review reads
        # readable frames and returns scene-addressed issues.
        inspection: dict[str, Any] = {}
        try:
            from video.deterministic_inspection import inspect as _inspect

            inspection = _inspect(final_path, master_timeline).to_dict()
            (out_dir / "inspection.json").write_text(
                json.dumps(inspection, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            if inspection.get("problems"):
                self.logger.warning("Inspection: %s", "; ".join(inspection["problems"])[:300])
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("deterministic inspection failed: %s", exc)

        try:
            review = editor.review_video(
                final_path,
                str(out_dir),
                timeline=master_timeline,
                duration=float(getattr(master_timeline, "total_duration", 0.0) or 0.0),
                kind="vertical Hindi news Short",
                learn=False,
                recipe=recipe,
            )
        except Exception as exc:  # noqa: BLE001
            review = {"score": None, "review_available": False, "notes": [str(exc)[:100]], "bad_tiles": []}
        review["inspection"] = inspection
        try:
            (out_dir / "editor_review.json").write_text(
                json.dumps(review, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001
            pass
        # ---- 5. scene-level re-edit: replace the pictures the editor flagged, render once more ----
        try:
            final_path, review = self._reedit(
                editor,
                recipe,
                review,
                clips,
                clip_meta,
                composer,
                voice,
                vcfg,
                tempo,
                final_path,
                out_dir,
            )
        except Exception as exc:
            self.logger.warning("re-edit skipped: %s", exc)
        try:
            editor._learn(recipe, review)
        except Exception:
            pass
        # ---- post-render vision audit: does the finished video show the right pictures? ----
        # Must run here: earlier the file does not exist yet, and _reedit() may already have
        # produced final_short_v2.mp4 instead of final_short.mp4.
        vision_report: dict[str, Any] = {
            "approved": True,
            "checked": 0,
            "rejected": [],
            "reason": "vision check disabled",
        }
        if getattr(self.config.media, "vision_check", True):
            try:
                from video.vision_audit import VisionAuditor
                from video.vision_check import make_vision_check as _mk

                judge = _mk(self.config.llm.key_pool().get("gemini") or [], max_calls=24)
                auditor = VisionAuditor(judge=judge, ffmpeg=shutil.which("ffmpeg"))
                vision_report = auditor.audit(
                    final_path,
                    master_timeline,  # MasterEditingTimeline dataclass or its dict form
                    out_dir / "vision_frames",
                )
                if vision_report.get("rejected"):
                    self.logger.warning(
                        "Vision audit rejected %d frame(s): %s",
                        len(vision_report["rejected"]),
                        vision_report["rejected"][:2],
                    )
                else:
                    self.logger.info(
                        "Vision audit: %s frame(s) judged, none rejected",
                        vision_report.get("checked"),
                    )
            except Exception as exc:  # noqa: BLE001 - an audit crash must not kill the render
                self.logger.warning("vision audit skipped: %s", exc)

        duration = probe_duration(final_path)
        qa = _render_qa(final_path)
        self.logger.info("Render QA: %s", qa)
        ok = (
            Path(final_path).exists()
            and Path(final_path).stat().st_size > 200_000
            and duration >= 10
        )
        storage_urls: dict[str, str] = {}
        try:  # free HF dataset storage (long videos outgrow GitHub artifacts)
            from core.hf_storage import store_from_config

            store = store_from_config(self.config)
            if store.enabled and ok:
                out_dir_path = Path(out_dir)
                candidates = {
                    "final_short.mp4": str(final_path),
                    "captions.srt": srt_path or "",
                    "thumbnail.jpg": str(out_dir_path / "thumbnail.jpg"),
                }
                storage_urls = store.upload_video(
                    video_id=kwargs.get("video_id", out_dir_path.name),
                    files={k: v for k, v in candidates.items() if v and Path(v).exists()},
                    meta={
                        "title": (script.get("title") or "")[:200],
                        "duration_sec": round(duration, 1),
                        "voice_provider": voice.provider,
                    },
                )
                if storage_urls:
                    self.logger.info("HF storage: %d artefact(s) mirrored", len(storage_urls))
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("HF storage skipped: %s", exc)

        return AgentResult(
            success=ok,
            data={
                "video_path": final_path,
                "audio_path": voice.audio_path,
                "captions_srt": srt_path,
                "duration": round(duration, 1),
                "first_image": first_image,
                "media_credits": list(dict.fromkeys(credits)),
                "voice_provider": voice.provider,
                "editor_recipe": {k: v for k, v in recipe.items() if k != "notes"},
                "editor_review": review,
                "render_qa": qa,
                "sync_qa": vars(sync_report),
                "beats": len(beats),
                "visual_parts": len(clips),
                "images_found": sum(1 for a in assets.values() if a),
                "ai_images": sum(1 for a in assets.values() if a and a.source == "ai"),
                "visual_match": fig,
                # who owns which picture, by stable scene ID (never array index) — the report and
                # the publish gate both read this instead of re-deriving it from the render order
                "visual_ownership": [r.to_dict() for r in ownership_rows],
                "ownership_problems": ownership_problems,
                # proof that a model actually looked at the finished frames
                "vision_audit": vision_report,
                # proof that each upstream agent's work reached the render, and that the
                # edit plan was not overwritten on the way (directive Part 2.3)
                "consumption": consumption,
                # non-None when the script could not fit the short profile even at the
                # 1.08x natural ceiling — the gate must not publish a speed-compressed voice
                "script_overflow": overflow,
                "storage_urls": storage_urls,
                "master_timeline": master_timeline,
            },
            errors=[] if ok else ["rendered video missing or too small"],
        )

    def _reedit(
        self,
        editor,
        recipe,
        review,
        clips,
        clip_meta,
        composer,
        voice,
        vcfg,
        tempo,
        final_path,
        out_dir,
    ):
        score = review.get("score")
        bad = review.get("bad_tiles") or []
        if not score or score >= 8.5 or not bad:  # reviewer bar: 8.5/10
            return final_path, review
        starts, t = [], 0.0
        for c in clips:
            starts.append(t)
            t += c.duration / (tempo or 1.0)
        targets = set()

        # Prefer the reviewer's own timestamps. A `bad_tile` is a 3-second grid cell, so
        # `tile * 3 + 0.5` can land in the gap between two scenes or in the one before the
        # flagged one. The v2 review reports issue times directly; those are the truth.
        issue_times = [
            float(i.get("time", 0))
            for i in (review.get("issues") or [])
            if str(i.get("severity", "major")).lower() in ("critical", "major")
        ]
        for sec in issue_times or [tile * 3.0 + 0.5 for tile in bad]:
            past = [j for j, st in enumerate(starts) if st <= sec]
            idx = max(past) if past else 0
            if idx < len(clip_meta) and clip_meta[idx]["kind"] == "item":
                targets.add(idx)
        targets = sorted(targets)[:8]
        if not targets:
            return final_path, review
        replaced = 0
        for idx in targets:
            m = clip_meta[idx]
            spec = m["spec"]
            dest = Path(out_dir) / f"fix_{idx:03d}.jpg"
            old_src = getattr(m["asset"], "path", "")
            alt = None
            for fn in (
                lambda: spec.get("news_query")
                and self.media._news_photo(
                    spec["news_query"], dest, int(spec.get("_part", 0)) + 3, cycle=False
                ),
                lambda: spec.get("entity") and self.media._wikipedia_exact(spec["entity"], dest),
                lambda: self.media._cloudflare(
                    spec.get("visual") or spec.get("search", ""), dest, "news"
                ),
            ):
                try:
                    alt = fn()
                except Exception:
                    alt = None
                if alt and alt.path != old_src:
                    break
                alt = None
            if not alt:
                continue
            composer.compose_background(alt.path, m["bg"], seed=idx)
            if hasattr(self.renderer, "_depth_clips"):
                self.renderer._depth_clips.clear()
            if alt.source == "ai":
                _stamp(m["bg"], "सांकेतिक चित्र (AI)")
            replaced += 1
        if not replaced:
            return final_path, review
        self.logger.info("Re-edit: replaced %d flagged pictures, rendering again", replaced)
        second = str(Path(out_dir) / "final_short_v2.mp4")
        self.renderer.render(
            clips,
            voice.audio_path,
            second,
            music=vcfg.background_music,
            music_volume=vcfg.music_volume,
            tempo=tempo,
            sfx=vcfg.sound_effects,
            captions=getattr(self, "_captions_ass", None),
        )
        if not Path(second).exists():
            return final_path, review
        review2 = editor.review(second, recipe, str(out_dir), learn=False)
        new_score = review2.get("score")
        self.logger.info("Re-edit score %s -> %s", score, new_score)
        review2["previous_score"] = score
        review2["reedited"] = replaced
        # A re-edit must EARN its render. Accepting a second pass because its score merely
        # equals the first is how dry-run #85 shipped a 4.0 -> 4.0 "improvement": the pipeline
        # reported a re-edit, the pictures were replaced, and nothing got better. The new take
        # is kept only when it is measurably better; otherwise the original stands and the
        # unchanged score is reported honestly so the publish gate can block on it.
        if new_score is None:
            review2["re_edit_verdict"] = "unmeasured"
            return final_path, review
        if float(new_score) > float(score) + 0.4:
            review2["re_edit_verdict"] = "improved"
            return second, review2
        review2["re_edit_verdict"] = "no_improvement"
        review["re_edit_verdict"] = "no_improvement"
        review["re_edit_attempted"] = True
        return final_path, review

    def _captions(self, clips, clip_meta, tempo, out_dir, beat_words=None, seg_owner=None):
        """Word-synced Hindi captions aligned to real TTS WordBoundary timings when available."""
        from video.renderer import quantize_durations
        from video.subtitle_generator import SubtitleGenerator

        scale = 1.0 / (tempo or 1.0)
        q_durs = quantize_durations(
            [c.duration * scale for c in clips], fps=self.renderer.fps, tail=0.0
        )
        owner_words = {}
        if beat_words and seg_owner and len(beat_words) == len(seg_owner):
            for own, bw in zip(seg_owner, beat_words):
                owner_words[own] = bw
        words, t = [], 0.0
        for ci, (qd, m) in enumerate(zip(q_durs, clip_meta)):
            if m.get("kind") in ("hook", "item"):
                own = (m["beat"], m["part"])
                real_bw = owner_words.get(own) or []
                clip_end = round(t + qd, 3)
                if real_bw:
                    base0 = real_bw[0].start
                    orig_span = max((real_bw[-1].end - base0), 0.1)
                    wscale = min(qd * 0.95 / orig_span, scale * 1.15) if orig_span > qd else scale
                    for w in real_bw:
                        st = round(t + max(0.0, (w.start - base0) * wscale), 3)
                        en = round(
                            min(t + qd - 0.02, max(st + 0.04, t + (w.end - base0) * wscale)), 3
                        )
                        words.append(
                            {
                                "word": w.word,
                                "start": st,
                                "end": en,
                                "clip_idx": ci,
                                "clip_end": clip_end,
                            }
                        )
                else:
                    say = (m["spec"].get("say") or "").strip()
                    toks = say.split()
                    if toks:
                        lead, span = 0.05, max(0.1, qd * 0.94 - 0.05)
                        weights = [len(w) + 2 for w in toks]
                        tot = float(sum(weights))
                        cur = t + lead
                        for w, wt in zip(toks, weights):
                            d = span * wt / tot
                            words.append(
                                {
                                    "word": w,
                                    "start": round(cur, 3),
                                    "end": round(cur + d, 3),
                                    "clip_idx": ci,
                                    "clip_end": clip_end,
                                }
                            )
                            cur += d
            t += qd
        if not words:
            return None, None
        gen = SubtitleGenerator()
        ass = gen.generate_ass(
            words,
            str(Path(out_dir) / "captions.ass"),
            highlight_color="#FFD60A",
            font_size=90,
            margin_v=560,
        )
        srt = gen.generate_srt_from_words(words, str(Path(out_dir) / "captions.srt"))
        return ass, srt


_NUM = re.compile(
    r"(₹\s?[\d,.]+\s?(?:करोड़|लाख|हज़ार|हजार)?|[\d,.]+\s?(?:%|प्रतिशत|करोड़|लाख|हज़ार|हजार|किलो|किमी|मीटर|डॉलर|रुपये|साल|लोगों|लोग))"
)


def _stat(text: str) -> str:
    """The key number of a line ("₹500 करोड़", "40%") for an on-screen stat card, else ''."""
    m = _NUM.search(text or "")
    if not m:
        return ""
    val = m.group(1).strip().rstrip(",.")
    return val if any(ch.isdigit() for ch in val) and len(val) <= 16 else ""


def _render_qa(path: str) -> dict:
    """Post-render self-check (like a QC desk): black frames and dead air in the final MP4."""
    import subprocess

    out = {"black_s": 0.0, "silence_s": 0.0}
    try:
        r = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-i",
                path,
                "-vf",
                "blackdetect=d=0.4:pix_th=0.08",
                "-af",
                "silencedetect=n=-45dB:d=1.2",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
        log = r.stderr
        out["black_s"] = round(
            sum(float(x) for x in re.findall(r"black_duration:([\d.]+)", log)), 2
        )
        out["silence_s"] = round(
            sum(float(x) for x in re.findall(r"silence_duration: ([\d.]+)", log)), 2
        )
    except Exception as exc:
        out["error"] = str(exc)[:80]
    return out

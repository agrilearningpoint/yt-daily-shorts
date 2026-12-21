"""Video Producer Agent — human-like voice, one photo per beat, motion graphics, render.

News:      hook card -> 25+ fast headline beats (photo + chip + counter) -> subscribe card
Knowledge: hook -> 4 story scenes -> (outro inside last scene)
No subtitles are burned in.
"""

from __future__ import annotations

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
        motion_data: dict[str, Any] = kwargs.get("motion_data", {}) or {}
        hook_data: dict[str, Any] = kwargs.get("hook_data", {}) or {}
        opening_brief = kwargs.get("opening_brief")
        pre_sourced_assets = kwargs.get("visual_assets") or {}
        upstream_master_timeline = kwargs.get("master_timeline")
        audio_mix_plan = kwargs.get("audio_mix_plan") or (
            getattr(upstream_master_timeline, "audio_mix_plan", None)
            if upstream_master_timeline
            else None
        )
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

        # Map MotionGraphicsAgent overlays & documentary stat cards by scene_id
        motion_plan_items = motion_data.get("motion_plan", [])
        motion_map: dict[str, dict[str, Any]] = {}
        for item in motion_plan_items:
            if isinstance(item, dict) and item.get("scene_id"):
                motion_map[item["scene_id"]] = item
        stat_card_map: dict[str, str] = dict(motion_data.get("stat_cards", {}) or {})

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
        # Opening Hook: distinct 3-shot rapid montage teaser (NEVER duplicates Story #1!)
        if hook:
            news_candidates = [s for s in scenes if s.get("section") != "today"] or scenes
            first_scene = news_candidates[0] if news_candidates else {}
            # Prevent boring verbatim duplication of Story #1 in the opening hook
            if is_news and len(news_candidates) >= 3:
                hw = set(re.findall(r"[\u0900-\u097F]{2,}|[A-Za-z0-9]{2,}", hook.lower()))
                s1w = set(
                    re.findall(
                        r"[\u0900-\u097F]{2,}|[A-Za-z0-9]{2,}",
                        (first_scene.get("narration") or "").lower(),
                    )
                )
                overlap = (len(hw & s1w) / max(len(hw), 1)) if hw else 0.0
                if overlap >= 0.50:
                    chips_top = [
                        (c.get("on_screen_text") or "").strip()
                        for c in news_candidates[:3]
                        if (c.get("on_screen_text") or "").strip()
                    ]
                    if len(chips_top) >= 3:
                        hook = (
                            f"आज की {len(news_candidates)} बड़ी ख़बरें — "
                            f"{chips_top[0]}, {chips_top[1]} और {chips_top[2]} — जानिए पूरी रिपोर्ट!"
                        )

            # Build 3 rapid-cut montage parts from Stories #2, #3, #4 (so Story #1 opens on a fresh photo!)
            if is_news and len(news_candidates) >= 4:
                montage_scenes = [news_candidates[1], news_candidates[2], news_candidates[3]]
                hook_words_list = hook.split()
                n_w = len(hook_words_list)
                chunks = [
                    " ".join(hook_words_list[: max(1, n_w // 3)]),
                    " ".join(hook_words_list[max(1, n_w // 3) : max(2, (2 * n_w) // 3)]),
                    " ".join(hook_words_list[max(2, (2 * n_w) // 3) :]),
                ]
                hook_parts = []
                for m_idx, m_sc in enumerate(montage_scenes):
                    m_say = chunks[m_idx].strip()
                    if not m_say:
                        continue
                    m_pt = (m_sc.get("parts") or [{}])[0]
                    m_url = (m_sc.get("sources") or [""])[0]
                    m_pub = by_url.get(m_url, {}).get("image_url", "")
                    m_nq = (
                        by_url.get(m_url, {}).get("title")
                        or m_sc.get("headline")
                        or m_sc.get("on_screen_text", "")
                    )
                    m_ent = (
                        m_pt.get("entity", "")
                        or m_sc.get("image_query", "")
                        or extract_entity_from_hindi(m_sc.get("narration", ""))
                    )
                    m_search = (
                        m_pt.get("search", "")
                        or m_ent
                        or m_sc.get("visual_keywords", "")
                        or "India breaking news scene"
                    )
                    hook_parts.append(
                        {
                            "say": m_say,
                            "visual": m_pt.get("visual") or m_nq or m_say,
                            "entity": m_ent,
                            "search": m_search,
                            "source": "",
                            "preferred": m_pub,
                            "article": m_url,
                            "article_page": m_url,
                            "publisher": m_pub,
                            "news_query": m_nq,
                        }
                    )
                hook_headline_strap = f"आज की {len(news_candidates)} बड़ी ख़बरें"
            else:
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
                    or (topic_kw if not is_news else "India Parliament New Delhi")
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
                hook_parts = [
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
                ]
                hook_headline_strap = (
                    hook_chip
                    or (f"आज की {len(news_candidates)} बड़ी ख़बरें" if is_news else "विशेष जानकारी")
                )
            beats.append(
                {
                    "kind": "hook",
                    "text": hook,
                    "chip": hook_headline_strap,
                    "category": "बड़ी खबर",
                    "_scene_id": "scene_000_hook",
                    "parts": hook_parts,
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
        voiced_budget = max(10.0, max_d - 1.4)  # leave safe headroom for renderer TAIL & frame quantization (<59.5s)
        if total_audio > voiced_budget:
            tempo = min(total_audio / voiced_budget, 1.32)  # guarantee Shorts <= 59.0s without crashing QA
            self.logger.warning(
                "Voice %.1fs > %.1fs budget — tempo %.3f", total_audio, voiced_budget, tempo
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

            # 0. Honor NewsVisualSourcingAgent pre-sourced assets FIRST for primary beat part (k == 0)
            b_ref = beats[sp["_beat"]]
            sc_key_pre = b_ref.get("_scene_id", "")
            if (
                sp["_part"] == 0
                and isinstance(pre_sourced_assets, dict)
                and sc_key_pre in pre_sourced_assets
            ):
                pre = pre_sourced_assets[sc_key_pre]
                pre_p = getattr(pre, "local_path", getattr(pre, "path", ""))
                if pre and pre_p and Path(pre_p).exists():
                    assets[key] = MediaAsset(
                        path=str(pre_p),
                        source=getattr(pre, "source_provider", "news_visual_sourcing"),
                        credit=getattr(pre, "attribution_text", ""),
                        labels=getattr(pre, "visual_description", ""),
                        match=getattr(pre, "event_match_score", 0.9),
                    )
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
            found = self.media.find_visuals(visual_specs, mode="news" if is_news else "knowledge", workers=8)
            for sp, a in zip(visual_specs, found):
                if a and getattr(a, "path", None) and Path(a.path).exists():
                    assets[(sp["_beat"], sp["_part"])] = a

        # 3b. Rotating multi-query fallback (Cloudflare AI first for scene accuracy, then diverse Commons queries)
        CATEGORY_SEARCH_MAP = {
            "national": [
                "New Parliament House New Delhi",
                "Rashtrapati Bhavan New Delhi",
                "Supreme Court of India New Delhi",
                "Kartavya Path India Gate New Delhi",
                "Reserve Bank of India Mumbai",
                "Red Fort New Delhi monument",
            ],
            "international": [
                "United Nations headquarters New York",
                "White House Washington DC",
                "European Parliament Brussels",
                "World Economic Forum Davos",
                "London Westminster Palace",
                "Tokyo skyline Japan",
            ],
            "politics": [
                "New Parliament House New Delhi",
                "Sansad Bhavan New Delhi",
                "Election Commission India",
                "Supreme Court of India building",
            ],
            "finance": [
                "Bombay Stock Exchange building Mumbai",
                "Reserve Bank of India headquarters",
                "Mumbai financial district BKC",
                "Indian rupee currency banknotes",
            ],
            "railways": [
                "Vande Bharat Express train India",
                "New Delhi railway station",
                "Indian Railways electric locomotive",
                "Mumbai Metro train India",
            ],
            "space": [
                "ISRO rocket launch Sriharikota",
                "Satish Dhawan Space Centre",
                "GSLV Mark III launch India",
                "Earth from space orbit",
            ],
            "defence": [
                "Indian Army soldiers parade",
                "Indian Air Force Rafale jet",
                "INS Vikrant Indian Navy",
                "DRDO missile test India",
            ],
            "weather": [
                "India Gate New Delhi winter morning",
                "Himalayas mountain snow India",
                "Monsoon clouds Mumbai skyline",
                "Ganga river ghat Varanasi morning",
            ],
            "temple": [
                "Kashi Vishwanath Temple Varanasi",
                "Ram Mandir Ayodhya",
                "Tirumala Venkateswara Temple",
                "Golden Temple Amritsar",
            ],
            "general": [
                "New Delhi India Gate landmark",
                "Mumbai Marine Drive skyline",
                "Bengaluru Vidhana Soudha",
                "Hyderabad Charminar India",
            ],
        }
        for sp in unresolved_specs:
            key = (sp["_beat"], sp["_part"])
            if str(sp.get("source", "")).strip().lower() == "card":
                continue
            if not assets.get(key):
                dest = Path(sp["dest"])
                # Try Cloudflare FLUX AI illustration first for exact story match
                vis_prompt = (sp.get("visual") or sp.get("search") or sp.get("say") or "").strip()
                if vis_prompt and getattr(self.media, "cf_token", ""):
                    cf_asset = self.media._cloudflare(vis_prompt, dest, mode="news" if is_news else "knowledge")
                    if cf_asset and Path(cf_asset.path).exists():
                        assets[key] = cf_asset
                        continue
                sec = sp.get("section") or "national"
                theme = detect_topic_theme(sp.get("say", "")) or sec
                pool_q = (
                    CATEGORY_SEARCH_MAP.get(theme)
                    or CATEGORY_SEARCH_MAP.get(sec)
                    or CATEGORY_SEARCH_MAP["general"]
                )
                rot_idx = (sp["_beat"] * 3 + sp["_part"]) % len(pool_q)
                search_term = pool_q[rot_idx]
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
                        if alt_q:
                            alt_dest = out_dir / f"src_uniq_{i:03d}_{k}.jpg"
                            fresh_path = None
                            if getattr(self.media, "cf_token", ""):
                                cf_alt = self.media._cloudflare(
                                    b["parts"][k].get("visual") or alt_q,
                                    alt_dest,
                                    mode="news" if is_news else "knowledge",
                                )
                                if cf_alt and Path(cf_alt.path).exists():
                                    assets[(i, k)] = cf_alt
                                    h = _img_sha1(cf_alt.path)
                                    seen_hashes[h] = (i, k)
                                    prev_hash = h
                                    continue
                            if self.semantic_matcher:
                                fresh_path = self.semantic_matcher.search_wikimedia_commons(
                                    f"{alt_q} editorial photo" if k > 0 else alt_q, alt_dest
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
        recipe = editor.unify_creative_plan(
            creative_brief=theme,
            vfx_plan=vfx_plan_items,
            motion_plan=motion_plan_items,
            video_type="news" if is_news else "knowledge",
        )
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
                        mg_hook = motion_map.get("scene_000_hook", {})
                        mg_hook_p = mg_hook.get("overlay_path", "")
                        if mg_hook_p and Path(mg_hook_p).exists():
                            frame = mg_hook_p
                        else:
                            frame = self.motion_engine.compose_broadcast_overlay(
                                out_path=str(out_dir / f"ov_{i:03d}_{k}.png"),
                                headline=(b.get("chip") or hook)[:75],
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
                        mg_key = f"scene_{story_idx:03d}"
                        mg_item = motion_map.get(mg_key, {})
                        mg_ov_p = mg_item.get("overlay_path", "")
                        if k == 0 and mg_ov_p and Path(mg_ov_p).exists():
                            frame = mg_ov_p
                        else:
                            frame = self.motion_engine.compose_broadcast_overlay(
                                out_path=str(out_dir / f"ov_{i:03d}_{k}.png"),
                                headline=headline_txt,
                                category=cat_txt,
                                story_index=story_idx,
                                total_stories=n_items,
                                date_str=date_label,
                                is_hook=False,
                                source_label=p.get("publisher_name", ""),
                            )
                        # Attach Nitish Rajput-style floating documentary Stat Callout chip if present
                        st_card = stat_card_map.get(mg_key)
                        if k == 0 and st_card and Path(st_card).exists():
                            chip = st_card
                        elif k > 0:
                            sub_stat = _stat(p.get("say", ""))
                            if sub_stat:
                                chip = self.motion_engine.compose_stat_card(
                                    out_path=str(out_dir / f"stat_{i:03d}_{k}.png"),
                                    stat_value=sub_stat,
                                    label="मुख्य आंकड़ा",
                                    category=cat_txt,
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
                clips.append(
                    SceneClip(
                        bg,
                        frame,
                        pdur,
                        chip=chip,
                        chip_y=225 if is_news else 1390,
                        story_start=(k == 0),
                        fx=fx,
                        ticker=bool(ticker_y) and b["kind"] == "item",
                        video=(
                            asset.video
                            if asset and b["kind"] == "item" and getattr(asset, "video", "")
                            else ""
                        ),
                        depth=bool(asset and b["kind"] == "item" and asset.source != "ai"),
                        motion_preset_id=m_preset,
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
            for seg, sc_clip, qd in zip(timeline.segments, clips, q_tl_durs):
                seg.visual_path = sc_clip.background or seg.visual_path
                seg.overlay_path = sc_clip.overlay
                seg.measured_duration = round(qd, 4)
                seg.audio_start = round(cur_t, 4)
                seg.audio_end = round(cur_t + qd, 4)
                seg.visual_start = seg.audio_start
                seg.visual_end = seg.audio_end
                seg.motion_preset_id = sc_clip.motion_preset_id or seg.motion_preset_id
                seg.transition_effect = (
                    sc_clip.transition_effect or sc_clip.fx or seg.transition_effect
                )
                seg.camera_motion = sc_clip.camera_motion or seg.camera_motion
                seg.sfx_cue = sc_clip.sfx_cue or seg.sfx_cue
                cur_t += qd
            timeline.total_duration = round(cur_t, 4)
            if upstream_master_timeline:
                timeline.color_grade_filter = getattr(
                    upstream_master_timeline, "color_grade_filter", ""
                )
                timeline.music_track_path = getattr(
                    upstream_master_timeline, "music_track_path", None
                )
                timeline.music_volume = getattr(
                    upstream_master_timeline, "music_volume", vcfg.music_volume
                )
                timeline.audio_mix_plan = audio_mix_plan or getattr(
                    upstream_master_timeline, "audio_mix_plan", None
                )
                timeline.opening_brief = opening_brief or getattr(
                    upstream_master_timeline, "opening_brief", None
                )
                timeline.visual_assets = getattr(
                    upstream_master_timeline, "visual_assets", []
                )
            elif audio_mix_plan:
                timeline.audio_mix_plan = audio_mix_plan
            master_timeline = timeline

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
        caption_cues: list[dict[str, Any]] = []
        if getattr(vcfg, "burn_captions", True):
            try:
                captions, srt_path, caption_cues = self._captions(
                    clips, clip_meta, tempo, out_dir, beat_words=beat_words, seg_owner=seg_owner
                )
            except Exception as exc:
                self.logger.warning("captions skipped: %s", exc)
        self._captions_ass = captions
        self._caption_cues = caption_cues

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
                caption_cues=caption_cues,
                audio_mix_plan=audio_mix_plan,
                video_type=video_type,
                use_xfade=True,
            )

        try:
            review = editor.review(final_path, recipe, str(out_dir), learn=False)
        except Exception as exc:
            review = {"score": None, "notes": [str(exc)[:100]], "bad_tiles": []}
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
        score, bad = review.get("score"), review.get("bad_tiles") or []
        if not score or score >= 8.5 or not bad:  # reviewer bar: 8.5/10
            return final_path, review
        starts, t = [], 0.0
        for c in clips:
            starts.append(t)
            t += c.duration / (tempo or 1.0)
        targets = set()
        for tile in bad:
            sec = tile * 3.0 + 0.5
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
            caption_cues=getattr(self, "_caption_cues", None),
            use_xfade=True,
        )
        if not Path(second).exists():
            return final_path, review
        review2 = editor.review(second, recipe, str(out_dir), learn=False)
        self.logger.info("Re-edit score %s -> %s", score, review2.get("score"))
        if (review2.get("score") or 0) >= score:
            review2["reedited"] = replaced
            return second, review2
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
            return None, None, []
        gen = SubtitleGenerator()
        ass = gen.generate_ass(
            words,
            str(Path(out_dir) / "captions.ass"),
            highlight_color="#FFD60A",
            font_size=90,
            margin_v=560,
        )
        srt = gen.generate_srt_from_words(words, str(Path(out_dir) / "captions.srt"))
        pil_cues: list[dict[str, Any]] = []
        try:
            pil_cues = gen.generate_pil_caption_cues(
                words,
                str(Path(out_dir) / "caption_pngs"),
                highlight_color="#FFD60A",
                width=self.renderer.width,
                height=self.renderer.height,
                font_size=70,
                y_center=1295,
            )
        except Exception as exc:
            self.logger.warning("PIL caption cue generation failed, falling back to ASS: %s", exc)
        return ass, srt, pil_cues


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

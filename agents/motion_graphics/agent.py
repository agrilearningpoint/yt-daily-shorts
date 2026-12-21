"""Motion Graphics Agent — designs documentary-grade overlays, stat callouts, and kinetic presets.

Produces structured MotionGraphicsPlanItem items and renders clean editorial lower-thirds,
story progress counters, source attribution strips, and stat callout chips wired directly
into VideoProducerAgent and MasterEditingDirectorAgent.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, List

from agents.base_agent import AgentResult, BaseAgent
from core.agent_contracts import MotionGraphicsPlanItem
from video.motion_graphics import MotionGraphicsEngine
from video.motion_presets import MotionPresetCatalog

logger = logging.getLogger("agents.motion_graphics")

_STAT_RE = re.compile(
    r"(₹\s?[\d,.]+\s?(?:करोड़|लाख|हज़ार|हजार|अरब)?|[\d,.]+\s?(?:%|प्रतिशत|करोड़|लाख|हज़ार|हजार|किलो|किमी|मीटर|डॉलर|रुपये|साल|लोगों|लोग))"
)


def _extract_stat(text: str) -> str:
    m = _STAT_RE.search(text or "")
    if not m:
        return ""
    val = m.group(1).strip().rstrip(",.")
    return val if any(ch.isdigit() for ch in val) and len(val) <= 18 else ""


class MotionGraphicsAgent(BaseAgent):
    """Orchestrates editorial documentary lower-thirds, category badges, stat cards, and counters."""

    name = "motion_graphics"

    def __init__(self, config, state_manager) -> None:
        super().__init__(config, state_manager)
        channel = getattr(self.config.general, "channel_name", "BHARAT KI SOCH")
        self.engine = MotionGraphicsEngine(channel_name=channel)
        self.preset_catalog = MotionPresetCatalog.get_instance()

    async def execute(self, **kwargs: Any) -> AgentResult:
        script = kwargs.get("script", {}) or {}
        scenes = script.get("scenes", [])
        hook = kwargs.get("hook") or script.get("hook", "")
        opening_brief = kwargs.get("opening_brief")
        date_str = kwargs.get("date_str", "")
        research_items = kwargs.get("research_items", []) or []
        out_dir = kwargs.get("out_dir", "output/temp")
        Path(out_dir).mkdir(parents=True, exist_ok=True)

        by_url = {
            it.get("source_url"): it.get("source_name", "")
            for it in research_items
            if isinstance(it, dict) and it.get("source_url")
        }

        self.logger.info("Generating documentary motion graphics overlays for %d scenes", len(scenes))

        motion_plan: List[MotionGraphicsPlanItem] = []
        overlays: List[str] = []
        stat_cards: dict[str, str] = {}
        total = len(scenes)

        # 1. Opening Hook overlay
        if hook:
            hook_overlay = f"{out_dir}/overlay_hook.png"
            self.engine.compose_broadcast_overlay(
                out_path=hook_overlay,
                headline=hook[:75],
                category="बड़ी खबर",
                story_index=0,
                total_stories=total,
                date_str=date_str,
                is_hook=True,
            )
            overlays.append(hook_overlay)

            hook_preset = "opener_breaking_red_flash"
            if opening_brief and getattr(opening_brief, "motion_preset_ids", None):
                hook_preset = opening_brief.motion_preset_ids[0]

            motion_plan.append(
                MotionGraphicsPlanItem(
                    scene_id="scene_000_hook",
                    overlay_path=hook_overlay,
                    headline=hook[:75],
                    category_badge="बड़ी खबर",
                    story_counter=f"00/{total:02d}",
                    is_hook=True,
                    progress_percent=0.0,
                    motion_preset_id=hook_preset,
                )
            )

        # 2. Scene overlays + documentary stat callout cards
        headline_preset_cycle = [
            "headline_bottom_up",
            "headline_left_right_strap",
            "headline_double_chyron",
            "headline_masked_wipe",
        ]

        for idx, s in enumerate(scenes, 1):
            scene_id = f"scene_{idx:03d}"
            sc_overlay = f"{out_dir}/overlay_{scene_id}.png"
            headline = s.get("on_screen_text") or s.get("headline") or s.get("narration") or ""
            cat = s.get("category") or "राष्ट्रीय"
            src_url = (s.get("sources") or [""])[0] if isinstance(s.get("sources"), list) else ""
            src_label = by_url.get(src_url, "") or s.get("source_name", "")

            self.engine.compose_broadcast_overlay(
                out_path=sc_overlay,
                headline=headline[:68],
                category=cat,
                story_index=idx,
                total_stories=total,
                date_str=date_str,
                is_hook=False,
                source_label=src_label,
            )
            overlays.append(sc_overlay)

            # Generate documentary stat callout chip if scene contains a concrete figure
            stat_val = _extract_stat(s.get("narration", "") or headline)
            if stat_val:
                stat_path = f"{out_dir}/stat_{scene_id}.png"
                built = self.engine.compose_stat_card(
                    out_path=stat_path,
                    stat_value=stat_val,
                    label="मुख्य आंकड़ा",
                    category=cat,
                )
                if built:
                    stat_cards[scene_id] = built

            assigned_preset = headline_preset_cycle[(idx - 1) % len(headline_preset_cycle)]

            motion_plan.append(
                MotionGraphicsPlanItem(
                    scene_id=scene_id,
                    overlay_path=sc_overlay,
                    headline=headline[:68],
                    category_badge=cat,
                    story_counter=f"{idx:02d}/{total:02d}",
                    is_hook=False,
                    progress_percent=round(idx / max(total, 1), 2),
                    motion_preset_id=assigned_preset,
                )
            )

        return AgentResult(
            success=True,
            data={
                "motion_plan": [vars(item) for item in motion_plan],
                "overlays": overlays,
                "stat_cards": stat_cards,
                "total_overlays": len(overlays),
                "ticker_preset_id": "brand_ticker_transition",
            },
            errors=[],
        )

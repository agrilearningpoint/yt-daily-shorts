"""Prompt Engineer Agent — builds the script-writing prompt from research."""

from __future__ import annotations

from typing import Any

from agents.base_agent import AgentResult, BaseAgent
from core.duration import (
    MIN_NEWS_STORIES as MIN_STORIES,
    NEWS_TARGET_DURATION,
    WORDS_PER_SEC as _RATE,
    news_targets,
)
from prompts import render_prompt

# Natural Hindi narration speed at the configured voice speed (core.duration is the source of truth)
WORDS_PER_SEC = dict(_RATE)


class PromptEngineerAgent(BaseAgent):
    name = "prompt_engineer"

    def word_bounds(self, video_type: str = "knowledge") -> tuple:
        v = self.config.video
        wps = WORDS_PER_SEC["news" if video_type == "news" else "knowledge"]
        # The ceiling comes from config (Shorts allow 3 minutes since Oct 2024). Hard-coding 56/58
        # here silently capped every bulletin at under a minute no matter what the config said.
        if video_type == "news":
            secs = float(getattr(v, "news_target_duration", NEWS_TARGET_DURATION))
            ceiling = float(getattr(v, "news_max_duration", secs))
        else:
            secs = float(v.target_duration)
            ceiling = float(v.max_duration)
        return int(secs * wps * 0.85), int(min(secs * wps * 1.02, ceiling * wps))

    async def execute(self, **kwargs: Any) -> AgentResult:
        video_type = kwargs.get("video_type", "news")
        research_data = kwargs.get("research_data", {}) or {}
        category = kwargs.get("topic_category", "")
        items = research_data.get("items", [])
        min_w, max_w = self.word_bounds(video_type)

        if video_type == "news":
            t = news_targets(self.config.video, items)
            if t["total"] < MIN_STORIES:
                return AgentResult(
                    success=False,
                    errors=[
                        f"only {t['total']} fresh (<24h, dated) stories available, need {MIN_STORIES}; not using old news"
                    ],
                )
            wps = WORDS_PER_SEC["news"]
            min_w = int(t["seconds"] * wps * 0.85)
            # Was hard-coded to 58 s, so the writer could never fill a longer bulletin and the
            # script silently lost stories. Follow the configured ceiling instead.
            ceiling = float(getattr(self.config.video, "news_max_duration", t["seconds"]))
            max_w = int(min(t["seconds"] * wps * 1.02, ceiling * wps))
            daily = research_data.get("daily") or {}
            prompt = render_prompt(
                "scripting/news_script.j2",
                {
                    "items": items,
                    "count": t["total"],
                    "seconds": t["seconds"],
                    "national": t["national"],
                    "international": t["international"],
                    "min_words": min_w,
                    "max_words": max_w,
                    "facts": daily.get("facts") or {},
                    "rashifal": daily.get("rashifal") or [],
                    "trading": daily.get("trading") or [],
                    "has_today": bool(daily.get("facts")),
                },
            )
            return AgentResult(
                success=True,
                data={"prompt": prompt, "min_words": min_w, "max_words": max_w, "targets": t},
                metadata={"video_type": video_type},
            )
        else:
            if not items:
                return AgentResult(success=False, errors=["No research topic available"])
            prompt = render_prompt(
                "scripting/knowledge_script.j2",
                {"topic": items[0], "category": category, "min_words": min_w, "max_words": max_w},
            )

        return AgentResult(
            success=True,
            data={"prompt": prompt, "min_words": min_w, "max_words": max_w},
            metadata={"video_type": video_type},
        )

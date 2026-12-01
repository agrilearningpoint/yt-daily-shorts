# BHARAT KI SOCH — Editor V2: Baseline Audit

**Date:** 2026-11-30
**Branch:** `feat/documentary-editor-v2`
**Base SHA:** `4301ea5` (main)
**Method:** read the code, ran the renderer, measured the output. No claim here is inferred from the README.

---

## 1. The claim under test

The directive states: *"several agents generate editing plans, but the final producer independently constructs scenes… A successful agent execution does not guarantee that its output is actually used."*

**Verdict: TRUE.** And worse than stated.

---

## 2. Evidence A — the producer overwrites the editor

`agents/video_producer/agent.py`, lines 920–941. After `MasterEditingDirectorAgent` returns an authoritative `MasterEditingTimeline`, the producer rewrites **11 of its fields**:

| Field | Line | Effect |
|---|---|---|
| `visual_path` | 922 | producer's background wins |
| **`overlay_path`** | **923** | **`= sc_clip.overlay` — unconditionally replaced, no fallback** |
| `motion_preset_id` | 931 | producer's choice wins when set |
| `transition_effect` | 932–934 | producer's effect wins when set |
| `camera_motion` | 935 | producer's motion wins when set |
| `sfx_cue` | 936 | producer's cue wins when set |
| durations/timings | 924–930 | measured timings (legitimately) |

`seg.overlay_path = sc_clip.overlay` has **no `or seg.overlay_path` guard**. Whatever the MasterEditingDirector and MotionGraphicsAgent decided about the overlay is discarded, every single scene.

---

## 3. Evidence B — the motion preset library is dead on real photos

This is the finding that explains the 4/10.

`video/renderer.py` line 284:

```python
if preset_filter and not preset_filter.startswith(("zoompan=", "overlay=", "split", "scale=")):
    extra_fx = f",{preset_filter}"
```

The `depth` path is taken for **every genuine photograph**: producer line 888 sets
`depth=bool(asset and b["kind"] == "item" and asset.source != "ai")`, and
`config/settings.yaml` sets `depth_motion: true`.

So on every real photo, any preset whose filter starts with `zoompan=`, `overlay=`, `split` or `scale=` is **silently dropped**.

Counted from the catalog:

| Filter head | Presets |
|---|---|
| `fade` | 11 |
| **`zoompan`** | **11 ← dropped** |
| `eq` | 3 |
| **`scale`** | **3 ← dropped** |
| **`overlay`** | **2 ← dropped** |
| **`split`** | **3 ← dropped** |
| gblur / boxblur / vignette / rgbashift | 5 |
| **no ffmpeg template at all** | **18** |

**19 of 56 presets can never run on a real photo. 18 more have no template to run.**

### Measured proof

Rendered five different presets against the *same* photo through the real `VideoRenderer`, `depth=True`, then hashed frame at 0.4 s:

```
preset                     frame md5
photo_slow_push_in         f07318a94d3eea7f
photo_parallax_drift       f07318a94d3eea7f
photo_pan_left             f07318a94d3eea7f
opener_zoom_punch          f07318a94d3eea7f
headline_bottom_up         f07318a94d3eea7f

5 presets → 1 distinct frame
```

The library is decorative. Every photograph gets the same motion.

---

## 4. Evidence C — the publish gate never reads the editor's score

`core/publish_gate.py`:

- `grep -c "editor_review\|EditorDirector" core/publish_gate.py` → **0**
- `min_editor_score = 6.0` (line 48) — and it is applied to the **Quality Manager's pre-render** score, not to `production["editor_review"]`
- `critical=False  # a soft signal; the hard checks above decide publication` (line 386)

Consequence: dry-run #85 produced `Editor review: score=4.0`, the gate approved 13 checks, and the pipeline declared success. **A 4/10 video can be published today.** The directive's Part 11 and Part 13 describe exactly this.

---

## 5. Evidence D — vision audit samples the beginning only

`video/vision_audit.py` lines 123–125:

```python
step = max(1, len(beats) // max(1, self.max_frames))     # max_frames = 12
sampled = beats[::step][: self.max_frames]
```

With 40 beats: `step = 3` → samples beats 0, 3, 6 … 33. **Beats 34–39 are never inspected.**

`audit_saved_frames()` is blunter still — `beats[: self.max_frames]`.

There is no coverage metric; `checked > 0` is treated as a pass.

---

## 6. Evidence E — the editor reviews a thumbnail strip

`video/editor_director.py` line 207:

```python
f"fps=1/3,scale=200:-1,tile=8x{rows}"
```

One frame every 3 s, each **200 px wide**, tiled 8 across. For a 59 s video that is 20 frames at 200×355 px in one image. Fine text, matras, face obstruction and sub-second graphic errors are physically unreadable at that size. The directive's Part 11 is accurate.

---

## 7. Evidence F — narration overflow is solved by speeding up the voice

`agents/video_producer/agent.py` line 406:

```python
tempo = min(total_audio / voiced_budget, 1.35)   # WSOLA atempo preserves pitch
```

The ceiling is **1.35×**, not 1.08×. Dry-run #85 hit 1.219× with the script otherwise unchanged, and the pipeline considered that a fix. The script was never shortened.

---

## 8. What already exists (do not duplicate)

| Capability | Where | State |
|---|---|---|
| Agent wiring audit, 20 stages, contract check | `core/agent_registry.py` | **works** — reports `20/20 stages ran` |
| Scene→asset ownership by stable ID | `core/visual_ownership.py` | **works** — 113 lines, ID-based already |
| Fail-closed publish gate with evidence | `core/publish_gate.py` | **works** — but missing editor + vision coverage |
| 56-preset motion library | `video/motion_presets/` | exists, **half-connected** |
| 2.5D depth parallax from real photos | `video/parallax.py` | **works** (onnxruntime depth model) |
| Word-boundary TTS timing | `video/tts.py` | works |
| Contact-sheet editor review | `video/editor_director.py` | **too coarse**, must be rebuilt |
| Document contracts (`TimelineSegmentContract`, `MasterEditingTimeline`) | `core/agent_contracts.py` | **exists — extend, do not replace** |

No map, chart or timeline renderer exists anywhere (`grep` for matplotlib/geopandas/folium → nothing). Those are genuinely absent and must be built.

---

## 9. Root cause, stated once

Three disconnects compound:

1. **Plan → render disconnect.** The producer re-derives over the editor's plan (11 fields, one unconditional).
2. **Preset → filter disconnect.** The renderer's guard drops 19 presets on the only path real photos take.
3. **Review → gate disconnect.** The only entity that judges storytelling has no vote at publication.

Fixing (3) alone would block the 4/10 video but not improve it.
Fixing (2) alone would add variety but not meaning.
Fixing (1) is what lets (2) and (3) be trusted.

---

## 10. Plan, in dependency order

| Phase | Change | Why this order |
|---|---|---|
| 1 | `EditDecisionList` + consumption report; producer renders the master plan | everything else writes into one structure |
| 2 | Un-drop presets: correct the depth-path guard, give the 18 template-less presets real filters | the immediate cause of "repetitive" |
| 3 | Editor review: readable multi-frame sheets + structured verdict + fail-closed re-edit | makes quality measurable |
| 4 | Gate: bind `editor_review`, vision coverage, minimum 8/10 | makes it enforced |
| 5 | Vision: balanced sampling + coverage metric | proves the whole video was seen |
| 6 | Script: dedupe + 1.08× tempo ceiling + overflow → rewrite | stops the band-aid |
| 7 | Documentary graphics: map, chart, timeline, source card | the actual new capability |

Each phase gets tests that fail before and pass after, and a rendered artifact as proof. No phase is called done because it compiles.

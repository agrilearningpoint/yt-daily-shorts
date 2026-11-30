# Background music (optional — and now REQUIRED to be real)

The renderer picks one track at random from this folder, keeps it quiet and ducks it under the
voice automatically.

**With no files here, videos are voice-only.** That is deliberate: the previous fallback was a
synthesised sine-tone drone (`assets/sfx/news_bed_loop.wav`), and listeners immediately described
it as unnatural / "AI-generated". A silent bed is better than a fake one.

## How to add real music (2 minutes)

1. Open **YouTube Studio → Audio Library** (Studio is already authorised for this channel).
2. Filter: Genre = *News / Cinematic*, Mood = *Dramatic* or *Inspirational*, Duration > 1:00.
3. Download 2–4 tracks that say **"No attribution required"**.
4. Rename them `news_bed_01.mp3`, `news_bed_02.mp3`, … and drop them in this folder.
5. Nothing else to change — `assets/music/README.md` is skipped, `.mp3` is picked up automatically.

Rules of thumb for a Hindi news bulletin:
- no vocals, no melody you can hum — it must sit under speech for 2 minutes,
- steady pulse, no big drops (they fight the vision cuts),
- check the track's Description for "Content ID" warnings; if in doubt, use the Audio Library
  filtered by "No attribution required".

`_rejected_synthetic/` holds the two generated files that were removed. Don't put them back.

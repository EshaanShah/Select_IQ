# Beta Showcase: demo video and poster

The video (B-20) and the poster (B-18) are built from the running app by the scripts here. If the UI changes, run them again.

**No photographs in this folder, with one exception:** `poster/final/` holds the finished poster, published with permission from everyone pictured. Captures, the video and other builds contain people's photos, so they are written to a private folder. `showcase-out/` is ignored by git.

| File | What it is |
|---|---|
| `facts.json` | Facts used by both: address, repository, test counts, coverage |
| `prepare_assets.py` | Small photo copies without camera data, and the QR code (decoded again to check it) |
| `video/script.mjs` | What the demo does and every caption |
| `video/capture.mjs` | Drives the real app and records it frame by frame |
| `video/compose.mjs`, `compose.html` | Builds the looping MP4 |
| `video/loop.html` | Full-screen looping player |
| `poster/content.json` | **All poster wording: team roles, benchmark results, moat, tools** |
| `poster/final/` | The finished poster: Arch E (36×48 in) and Arch D (24×36 in), PDF for print and PNG for screens |
| `poster/shots.mjs` | Phone screenshots for the user guide |
| `poster/build.mjs` | Builds the PDFs and previews |
| `poster/check_pdf.py` | Checks the finished PDFs: size, sheet filled, QR code scans |
| `poster/DESIGN_PHILOSOPHY.md` | Why the poster looks the way it does |

## Build everything

Needs the README's local setup, `uv`, `ffmpeg`, and Playwright's Chromium (`npx playwright install chromium`).

```bash
out=showcase-out; galleries=~/Downloads/sample-galleries

# 1. A showcase server with the sample galleries and real AI (see "Groq quota" below)
SELECTIQ_SAMPLE_GALLERY_ROOT=$galleries SELECTIQ_VISITOR_COOKIE_SECURE=false \
  SELECTIQ_DATA_ROOT=$PWD/$out/data SELECTIQ_DATABASE_URL=sqlite:///$PWD/$out/data/s.sqlite3 \
  PORT=8011 scripts/serve_public.sh

# 2. Photos and QR code
uv run --no-project --python backend/.venv/bin/python --with segno --with pillow --with opencv-python-headless \
  python showcase/prepare_assets.py --galleries $galleries --out $out/assets

# 3. Video
node showcase/video/capture.mjs --base http://localhost:8011 --out $out/capture
node showcase/video/compose.mjs --capture $out/capture --assets $out/assets --out $out/SelectIQ-demo-loop.mp4
cp showcase/video/loop.html $out/

# 4. Poster. --offline is a second server with SELECTIQ_MODEL_ADAPTER=fake and SELECTIQ_REASONER=fake,
#    used only for the A/B screen, so it makes no Groq call.
node showcase/poster/shots.mjs --base http://localhost:8011 --offline http://localhost:8012 --capture $out/capture --out $out/shots
node showcase/poster/build.mjs --capture $out/capture --assets $out/assets --shots $out/shots --out $out/poster
uv run --no-project --with pypdfium2 --with pillow --with numpy --with zxing-cpp python showcase/poster/check_pdf.py $out/poster/*.pdf
```

Use `compose.mjs --stills 4,20,60 --out $out/stills` to check frames before a full render. `compose.mjs` warns if the video isn't 2–3 minutes long, or if a caption is too short to read.

`capture.mjs --phase 1` stops after the AI has read the gallery. `--phase 2` re-records the choices, proposal and export from the same stored evidence, without calling Groq. The A/B answers are in `video/script.mjs`.

## Change the poster

Edit `poster/content.json` and run `build.mjs` again. Nothing else needs to change.

- **Roles:** `team`.
- **Benchmark (B-17):** `benchmark`. Every number comes from [the benchmark report](../docs/benchmarks/README.md); change the report first. The numbers were copied from it on December 1, 2026.
- **Test counts:** `facts.json`.

`build.mjs` fails if anything overflows the page or its margins. It writes Arch E (36×48 in) and Arch D (24×36 in) PDFs, a grayscale check, and a preview with every photograph blurred. To publish a new final, copy the two PDFs and two PNGs to `poster/final/`.

**Printing:** matte paper, "actual size" (100%), no "fit to page". The dark contact-sheet band runs to the left and right edges; a printer that can't print to the edge leaves a thin white margin there, which is fine.

## Play the video at the showcase

Copy `SelectIQ-demo-loop.mp4` and `loop.html` to the second device. Open `loop.html`, click once for full screen. It's silent, needs no network, and restarts by itself. (QuickTime: View → Loop.)

## Groq quota

The free tier allows 200,000 tokens a day for the whole team's key. The recorded 40-photo cull used about 10,400 (3 requests), so a 200-photo cull (8 requests) should use roughly three times that, and the free tier fits about 19 of the 40-photo culls a day. Check the remaining quota before recording, and before the event. While quota is short, `capture.mjs` cuts the waiting and labels the clip "Sped up, quota waits cut". Keep the laptop awake while recording: `caffeinate -is`, lid open.

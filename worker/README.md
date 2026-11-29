# Scan-to-CAD worker

Converts drawing PDFs for SITREP's **Import scanned drawing**. It runs as its own small service, separate from Vercel, because the conversion needs Tesseract, OpenCV and a few minutes of CPU per sheet.

```
SITREP (browser) ──upload PDF──▶ Supabase Storage "assets"
        │                              ▲
        └─POST /api/convert──▶ public.conversions (status=queued)
                                       │  claim_conversion()
                               worker ◀┘  runs converter/convert.py
                                  └──▶ uploads DXF zip, plan image, CSVs, review crops
                                       sets status=done + result
SITREP polls /api/convert/<id> and shows the results.
```

## What it needs
- `SUPABASE_URL`: the project URL (the same one as `NEXT_PUBLIC_SUPABASE_URL`).
- `SUPABASE_SERVICE_ROLE_KEY`: from Supabase → Project Settings → API keys. It bypasses row-level security, so it goes **only** into the worker's host as a secret, never into the web app or the repo.
- Optional: `ANTHROPIC_API_KEY` (a second read of unclear tags by Claude), `WORKER_NAME`, `POLL_SECONDS` (default 5), `CONVERTER_JOBS` (OCR processes run at once, default 2).
- Memory: **1 GB is enough** with `CONVERTER_JOBS=1`. Measured peaks: about 735 MB on the E-134 telecom sheet with tag reading, and 650 MB on the denser E-142 power sheet. `CONVERTER_JOBS=2` reads text faster and needs about 150 MB more.
  The converter works in tiles and shares the page between steps as a memory-mapped array, so memory doesn't grow with sheet size the way a whole-page pass would. Before this change the same run needed about 4 GB.
- The migration `supabase/migrations/20261129000000_drawing_conversions.sql` applied to the project.

## Deploy (any host that runs a Docker container)
**Railway:** New Project → Deploy from GitHub repo → set Root Directory to `worker` (it finds the Dockerfile) → add the variables above → deploy. The trial's 1 GB works with `CONVERTER_JOBS=1`.

**Fly.io:**
```
cd worker
fly launch --no-deploy            # pick a name and region
fly secrets set SUPABASE_URL=... SUPABASE_SERVICE_ROLE_KEY=...
fly scale memory 2048
fly deploy
```

It doesn't need a public port; it only makes outgoing calls to Supabase. One worker handles one sheet at a time. To work through a queue faster, run more copies (`claim_conversion` uses `skip locked`, so no two workers take the same job). If a worker dies mid-job, the job is picked up again after 30 minutes, up to 3 attempts.

## Run locally
```
pip install -r requirements.txt        # plus: apt install tesseract-ocr
SUPABASE_URL=... SUPABASE_SERVICE_ROLE_KEY=... python3 worker.py
```

## Test without Supabase
```
python3 tests/fake_supabase.py 8765 some-drawing.pdf '{"tag_formats":["[BLPSVW]H#-#-#-##"]}' &
SUPABASE_URL=http://127.0.0.1:8765 SUPABASE_SERVICE_ROLE_KEY=test-service-key python3 worker.py --once
cat fake_result.json
```

## The result SITREP gets (`conversions.result`)
```jsonc
{
  "kind": "raster" | "vector",
  "sheet": { "w_px", "h_px", "paper_w_in", "real_w_mm", "scale_source" },   // real_w_mm is null if no scale was found
  "assets": { "plan": "<id>.png", "dxf_zip": "<id>.zip", "tags_csv": "<id>.csv", "devices_csv": "<id>.csv" },
  "tags": [ { "tag", "status": "ok|review|unread", "conf", "alts": [], "u", "v", "crop": "<id>.png" } ],  // u, v = position as a fraction of the sheet
  "symbols": [ { "kind", "type", "note", "tag", "u", "v" } ],
  "counts": {...}, "seconds": 154
}
```

`converter/` is the converter itself. Its README, accuracy numbers and job settings are documented in the scan2cad package. The job settings SITREP sends are `scale` (e.g. `1/8=1`; leave it out to read the scale from the sheet), `tag_formats` (e.g. `[BLPSVW]H#-#-#-##`), and optionally `clean`.

## Clean floor plan (`clean` setting, scans only)
`{"text","tags","symbols","leaders","border","heavy": true/false, "symbol_max_ft": 3}`. `converter/clean.py` erases those kinds of marks from the scan and keeps walls, doors, stairs, fixtures and grid lines. The worker then uploads `assets.clean_plan` (the picture) and `assets.clean_dxf_zip` (the clean picture traced to DXF). Device-tag positions (`u`, `v`) apply to both plans, because the clean image is the same size.

- `symbol_max_ft`: the largest closed shape removed as a symbol, at the drawing's scale. Anything bigger (display tables, islands, counters) stays.
- `heavy`: also erases bold strokes (cable tray, conduit). This can take bold walls too, so it's off by default.
- Results on test sheets: E-143 (sound, security and fire alarm) comes out nearly clean. Dense power sheets like E-142 come out cleaner but not spotless, because symbols drawn into the linework can't be separated from it reliably.
- Adds about 15 seconds to a job, and peak memory is unchanged (about 735 MB).

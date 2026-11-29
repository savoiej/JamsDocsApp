"""Scan/PDF drawing -> layered DXF + device lists + review sheet.   (single entry point; worker-ready)

Usage: python3 -I convert.py <in.pdf> <out_dir> [--job job.json] [--page N]

job.json (all optional):
  scale           "1/8=1" (architectural, inch = foot) | "1:100" | omit = read from the sheet
  tag_formats     ["[BLPSVW]H#-#-#-##", ...]   omit = skip device-tag reading
  symbols_config  path to symbols JSON (example boxes / template images), relative to job.json
  clean           {"text","tags","symbols","leaders","heavy","border": true/false, "symbol_max_ft": 3}
                  also make a clean floor plan (scans only): <name>_clean.png + <name>_clean.dxf

Outputs in out_dir:  <name>.dxf, <name>_scan.png (raster only), <name>_device_tags.csv,
                     <name>_devices.csv, <name>_review.png, report.json
"""
import sys, os, re, json, time, shutil, argparse, subprocess
from concurrent.futures import ThreadPoolExecutor
import pymupdf

HERE = os.path.dirname(os.path.abspath(__file__))
PY = [sys.executable, '-I']

ap = argparse.ArgumentParser()
ap.add_argument('pdf'); ap.add_argument('out')
ap.add_argument('--job', default=None); ap.add_argument('--page', type=int, default=0)
a = ap.parse_args()
os.makedirs(a.out, exist_ok=True)
name = os.path.splitext(os.path.basename(a.pdf))[0]
job = json.load(open(a.job)) if a.job else {}
jobdir = os.path.dirname(os.path.abspath(a.job)) if a.job else '.'
report = dict(input=os.path.basename(a.pdf), page=a.page, steps={})
T0 = time.time()

def step(label, cmd):
    t = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True)
    report['steps'][label] = dict(seconds=round(time.time() - t, 1), log=r.stdout.strip().splitlines()[-3:])
    if r.returncode != 0:
        report['steps'][label]['error'] = r.stderr.strip().splitlines()[-5:]
        json.dump(report, open(os.path.join(a.out, 'report.json'), 'w'), indent=1)
        sys.exit(f'{label} failed:\n' + r.stderr[-2000:])
    print(f'[{time.time()-T0:5.0f}s] {label}: ' + (r.stdout.strip().splitlines() or [''])[-1], flush=True)

def parse_scale(s):
    s = (s or '').upper().replace('’', "'").replace('”', '"')
    m = re.search(r'(\d+)\s*/\s*(\d+)\s*"?\s*=\s*1\s*\'?', s)
    if m: return 12.0 / (int(m.group(1)) / int(m.group(2)))
    m = re.search(r'1\s*"\s*=\s*(\d+)\s*\'', s)
    if m: return 12.0 * int(m.group(1))
    m = re.search(r'1\s*:\s*(\d+)', s)
    if m: return float(m.group(1))
    return None

# ---------------- 1. what kind of page is this? ----------------
doc = pymupdf.open(a.pdf); page = doc[a.page]
n_paths = len(page.get_drawings())
area = page.rect.width * page.rect.height
img_cover = 0.0
for info in page.get_image_info():
    b = pymupdf.Rect(info['bbox']) & page.rect
    img_cover = max(img_cover, b.width * b.height / area)
kind = 'raster' if img_cover > 0.6 and n_paths < 300 else 'vector'
report.update(kind=kind, paths=n_paths, image_coverage=round(img_cover, 2),
              sheet_in=[round(page.rect.width / 72, 2), round(page.rect.height / 72, 2)])
print(f'page {a.page}: {kind} (vector paths {n_paths}, largest image covers {img_cover:.0%})', flush=True)

if kind == 'vector':
    cmd = PY + [os.path.join(HERE, 'vector_pdf.py'), a.pdf, os.path.join(a.out, name + '.dxf'),
                '--page', str(a.page), '--workdir', os.path.join(a.out, '_work')]
    if job.get('scale'): cmd += ['--scale', job['scale']]
    step('vector_pdf', cmd)
    report.update(json.load(open(os.path.join(a.out, name + '_report.json'))))
    os.remove(os.path.join(a.out, name + '_report.json'))
    report['seconds'] = round(time.time() - T0, 1)
    json.dump(report, open(os.path.join(a.out, 'report.json'), 'w'), indent=1)
    sys.exit(0)

# ---------------- 2. raster: render page upright at 300 dpi ----------------
wd = os.path.join(a.out, '_work'); os.makedirs(wd, exist_ok=True)
import cv2
import numpy as np
sys.path.insert(0, HERE)
from pageimg import load as load_page
doc.close()
up = os.path.join(wd, 'upright.png')
step('render', PY + [os.path.join(HERE, 'render_page.py'), a.pdf, str(a.page), wd])
PX_IN = 1 / 300   # paper inches per pixel

# ---------------- 3. OCR (horizontal + vertical text, in parallel) ----------------
t = time.time()
# tiled + parallel: ~15x faster than one full-page pass on dense sheets
for src_, dst_ in ((up, os.path.join(wd, 'ocr_h')), (os.path.join(wd, 'rot_cw.png'), os.path.join(wd, 'ocr_v'))):
    subprocess.run(PY + [os.path.join(HERE, 'ocr_tiled.py'), src_, dst_], check=True, capture_output=True)
report['steps']['ocr'] = dict(seconds=round(time.time() - t, 1))
print(f'[{time.time()-T0:5.0f}s] OCR done', flush=True)

# ---------------- 4. device tags ----------------
jobfile = os.path.join(wd, 'job.json'); json.dump(job, open(jobfile, 'w'))
if job.get('tag_formats'):
    step('tags', PY + [os.path.join(HERE, 'detect_tags.py'), wd, jobfile])
    step('tag_context', PY + [os.path.join(HERE, 'context_fix.py'), wd, jobfile])
    if os.environ.get('ANTHROPIC_API_KEY') and job.get('vision_review', True):
        step('vision_review', PY + [os.path.join(HERE, 'vision_review.py'), wd, jobfile])

# ---------------- 5. linework + text (pass 1) ----------------
step('vectorize', PY + [os.path.join(HERE, 'vectorize.py'), wd])

# ---------------- 6. symbols, then re-vectorize without them ----------------
if job.get('symbols_config'):
    step('symbols', PY + [os.path.join(HERE, 'symbols.py'), wd, os.path.join(jobdir, job['symbols_config'])])
    step('vectorize_2', PY + [os.path.join(HERE, 'vectorize.py'), wd])

# ---------------- 7. scale ----------------
R, src = None, None
if job.get('scale'):
    R, src = parse_scale(job['scale']), 'job setting'
if R is None:
    for tx in json.load(open(os.path.join(wd, 'vectors.json')))['texts']:
        if 'SCALE' in tx['text'].upper():
            R = parse_scale(tx['text'])
            if R: src = f'read from sheet: "{tx["text"]}"'; break
if R is None:
    sys.path.insert(0, HERE)
    from scalebar import find_scale
    R, why = find_scale(os.path.join(wd, 'ocr_h.tsv'), dpi=300, img_path=up)
    src = why if R else None
    if R is None:
        report['scale_note'] = why
if R is None:
    R, src = 1.0, 'NOT FOUND - drawing is in paper inches; set "scale" in the job'
S = R * PX_IN
report['scale'] = dict(real_in_per_paper_in=R, source=src)
print(f'[{time.time()-T0:5.0f}s] scale: 1 paper in = {R:g} real in ({src})', flush=True)

# ---------------- 8. DXF + review sheet ----------------
shutil.copy(up, os.path.join(a.out, name + '_scan.png'))
step('write_dxf', PY + [os.path.join(HERE, 'write_dxf.py'), wd, os.path.join(a.out, name + '.dxf'), str(S), name + '_scan.png'])

# ---------------- 8b. clean floor plan (optional) ----------------
if job.get('clean'):
    c = dict(job['clean'])
    ft = float(c.pop('symbol_max_ft', 3) or 3)
    # 1 real foot = 12/R paper inches = 3600/R px on the 300-dpi page
    c['symbol_max_px'] = int(round(ft * 3600 / R)) if R and R > 1 else 112
    cfile = os.path.join(wd, 'clean_options.json'); json.dump(c, open(cfile, 'w'))
    step('clean', PY + [os.path.join(HERE, 'clean.py'), wd, cfile])
    # trace the clean picture into its own DXF: a work folder with the clean page and no text
    wdc = os.path.join(a.out, '_clean'); os.makedirs(wdc, exist_ok=True)
    shutil.copy(os.path.join(wd, 'clean.npy'), os.path.join(wdc, 'upright.npy'))
    shutil.copy(os.path.join(wd, 'clean.png'), os.path.join(wdc, 'upright.png'))
    hdr = 'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'
    for f in ('ocr_h.tsv', 'ocr_v.tsv'):
        open(os.path.join(wdc, f), 'w').write(hdr)
    step('clean_vectorize', PY + [os.path.join(HERE, 'vectorize.py'), wdc])
    shutil.copy(os.path.join(wd, 'clean.png'), os.path.join(a.out, name + '_clean.png'))
    step('clean_dxf', PY + [os.path.join(HERE, 'write_dxf.py'), wdc, os.path.join(a.out, name + '_clean.dxf'), str(S), name + '_clean.png'])
    report['clean'] = json.load(open(os.path.join(wd, 'clean_report.json')))

im = load_page(up)
tiles = []
items = []
if os.path.exists(os.path.join(wd, 'tags.json')):
    items += [('tag', x) for x in json.load(open(os.path.join(wd, 'tags.json'))) if x['status'] != 'ok']
if os.path.exists(os.path.join(wd, 'symbols.json')):
    items += [('sym', x) for x in json.load(open(os.path.join(wd, 'symbols.json'))) if 'type' in x and not x.get('type')]
for kind_, x in items:
    if kind_ == 'tag':
        x0, y0, x1, y1 = x['box']; label = x['text'] if x['status'] == 'review' else '(unread) ' + x['text']
        alt = ' / '.join(x.get('alts', []))
    else:
        x0, y0 = int(x['x'] - x['w'] / 2), int(x['y'] - x['h'] / 2); x1, y1 = x0 + x['w'], y0 + x['h']
        label = f"{x['name']}: type?"; alt = x.get('type_raw', '')[:40]
    c = im[max(0, y0 - 6):y1 + 6, max(0, x0 - 6):x1 + 6]
    sc = min(1.6, 60 / max(c.shape[0], 1)); c = cv2.resize(c, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
    tile = np.full((66, 900, 3), 255, np.uint8); hh, ww = min(c.shape[0], 66), min(c.shape[1], 400)
    tile[:hh, :ww] = cv2.cvtColor(c[:hh, :ww], cv2.COLOR_GRAY2BGR)
    cv2.putText(tile, label, (420, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 110, 230), 2)
    if alt: cv2.putText(tile, 'alt: ' + alt, (420, 54), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (110, 110, 110), 1)
    tiles.append(tile)
if tiles:
    half = (len(tiles) + 1) // 2
    while len(tiles) < 2 * half: tiles.append(np.full((66, 900, 3), 255, np.uint8))
    cv2.imwrite(os.path.join(a.out, name + '_review.png'),
                np.hstack([np.vstack(tiles[:half]), np.full((66 * half, 20, 3), 220, np.uint8), np.vstack(tiles[half:])]))

# ---------------- 9. report ----------------
from collections import Counter
if os.path.exists(os.path.join(wd, 'tags.json')):
    report['tags'] = dict(Counter(x['status'] for x in json.load(open(os.path.join(wd, 'tags.json')))))
if os.path.exists(os.path.join(wd, 'symbols.json')):
    sy = json.load(open(os.path.join(wd, 'symbols.json')))
    report['symbols'] = {k: dict(Counter(str(x.get('type', x['name'])) for x in sy if x['name'] == k)) for k in {x['name'] for x in sy}}
report['review_items'] = len(items)
report['seconds'] = round(time.time() - T0, 1)
json.dump(report, open(os.path.join(a.out, 'report.json'), 'w'), indent=1)
print(f'done in {report["seconds"]}s -> {a.out}')

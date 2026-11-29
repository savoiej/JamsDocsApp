"""Vector (CAD-exported) PDF page -> DXF, without tracing pixels.
Usage: vector_pdf.py <in.pdf> <out.dxf> [--page N] [--scale "1/8=1"] [--workdir DIR]

* Geometry comes straight from the PDF's drawing commands (exact).
* Text: real PDF text spans if present; if the PDF only has glyph outlines
  (common with SHX fonts), the page is rendered at 300 dpi and OCR'd.
* Layers: PDF optional-content (OCG) layer names when present, else by line weight.
* Scale: --scale, else parsed from a 'SCALE: 1/8" = 1'-0"' style note, else 1:1 paper inches.
"""
import sys, os, re, math, json, argparse, subprocess
from collections import Counter, defaultdict
import pymupdf, ezdxf
from ezdxf.enums import TextEntityAlignment

ap = argparse.ArgumentParser()
ap.add_argument('pdf'); ap.add_argument('out')
ap.add_argument('--page', type=int, default=0)
ap.add_argument('--scale', default=None, help='architectural "1/8=1" (inch = foot) or ratio "1:100"')
ap.add_argument('--workdir', default=None)
a = ap.parse_args()

doc = pymupdf.open(a.pdf)
page = doc[a.page]
W, H = page.rect.width, page.rect.height      # points
drawings = page.get_drawings()
spans = []
for b in page.get_text('dict')['blocks']:
    for l in b.get('lines', []):
        for s in l['spans']:
            if s['text'].strip():
                spans.append(dict(text=s['text'].strip(), bbox=s['bbox'], size=s['size'], dir=l['dir'], origin=s['origin']))
print(f'page {W/72:.1f}x{H/72:.1f} in, {len(drawings)} paths, {len(spans)} text spans', flush=True)

# ---------------- text source ----------------
ocr_texts = []
small_filled = sum(1 for d in drawings if d.get('fill') is not None and d['rect'].width < 30 and d['rect'].height < 30)
if not spans and small_filled > 200:
    print(f'no real text; {small_filled} small filled shapes look like glyph outlines -> OCR', flush=True)
    wd = a.workdir or os.path.splitext(a.out)[0] + '_work'
    os.makedirs(wd, exist_ok=True)
    pix = page.get_pixmap(dpi=300, colorspace=pymupdf.csGRAY)
    png = os.path.join(wd, 'page300.png'); pix.save(png)
    subprocess.run(['tesseract', png, os.path.join(wd, 'ocr'), '--psm', '11', 'tsv'], capture_output=True)
    import csv
    rows = [r for r in csv.DictReader(open(os.path.join(wd, 'ocr.tsv')), delimiter='\t', quoting=csv.QUOTE_NONE)
            if r['level'] == '5' and r['text'] and r['text'].strip() and float(r['conf']) >= 60]
    lines = defaultdict(list)
    for r in rows:
        lines[(r['block_num'], r['par_num'], r['line_num'])].append(r)
    k = 72 / 300
    for ws in lines.values():
        ws.sort(key=lambda r: int(r['left']))
        txt = ' '.join(r['text'].strip() for r in ws)
        if not re.search(r'[A-Za-z0-9]', txt):
            continue
        x0 = min(int(r['left']) for r in ws); y1 = max(int(r['top']) + int(r['height']) for r in ws)
        h = sorted(int(r['height']) for r in ws)[len(ws) // 2]
        x1 = max(int(r['left']) + int(r['width']) for r in ws); y0 = min(int(r['top']) for r in ws)
        ocr_texts.append(dict(text=txt, x=x0 * k, y=y1 * k, h=h * k * 0.85, rot=0, box=(x0 * k, y0 * k, x1 * k, y1 * k)))
    print(f'OCR text lines: {len(ocr_texts)}', flush=True)

# ---------------- scale ----------------
def parse_scale(s):
    s = s.upper().replace('’', "'").replace('”', '"').replace('″', '"')
    m = re.search(r'(\d+)\s*/\s*(\d+)\s*"?\s*=\s*1\s*\'', s) or re.search(r'(\d+)/(\d+)=1$', s)
    if m:                                   # architectural: n/d inch = 1 foot
        return 12.0 / (int(m.group(1)) / int(m.group(2)))
    m = re.search(r'1\s*"\s*=\s*(\d+)\s*\'', s)
    if m:                                   # engineering: 1" = N'
        return 12.0 * int(m.group(1))
    m = re.search(r'1\s*:\s*(\d+)', s)
    if m:
        return float(m.group(1))
    return None

R, scale_src = None, None
if a.scale:
    R, scale_src = parse_scale(a.scale), 'given'
if R is None:
    for t in [s['text'] for s in spans] + [t['text'] for t in ocr_texts]:
        if 'SCALE' in t.upper():
            R = parse_scale(t)
            if R:
                scale_src = f'read from "{t}"'; break
if R is None:
    # re-read the area right of the word SCALE at 600 dpi with a fraction-only character set
    for t in ocr_texts:
        if 'SCALE' not in t['text'].upper():
            continue
        clip = pymupdf.Rect(t['x'], t['y'] - t['h'] * 1.6, t['x'] + t['h'] * 16, t['y'] + t['h'] * 0.6)
        pix = page.get_pixmap(dpi=600, clip=clip, colorspace=pymupdf.csGRAY)
        fn = os.path.join(a.workdir or os.path.splitext(a.out)[0] + '_work', 'scale.png'); pix.save(fn)
        for psm in ('7', '6'):
            r = subprocess.run(['tesseract', fn, '-', '--psm', psm, '-c',
                                "tessedit_char_whitelist=SCALE:0123456789/=-'\" ."], capture_output=True, text=True)
            R = parse_scale(r.stdout.replace('\n', ' '))
            if R:
                scale_src = f're-read near SCALE note: "{r.stdout.strip()}"'; break
        if R:
            break
if R is None:
    R, scale_src = 1.0, 'none found: paper inches'
print(f'scale: 1 paper inch = {R:g} real inches ({scale_src})', flush=True)

def P(x, y):  # points -> real inches, y up
    return (x / 72 * R, (H - y) / 72 * R)

# ---------------- layers ----------------
out = ezdxf.new('R2018', setup=True)
out.units = ezdxf.units.IN
msp = out.modelspace()
def layer_name(d):
    if d.get('layer'):
        return re.sub(r'[<>/\\":;?*|=`]', '_', d['layer'])[:255]
    w = d.get('width') or 0
    if d.get('fill') is not None and d.get('color') is None:
        return 'PDF-FILLS'
    return 'PDF-HEAVY' if w >= 1.2 else ('PDF-MEDIUM' if w >= 0.5 else 'PDF-LIGHT')
used = Counter()

def ensure(name):
    if name not in out.layers:
        out.layers.add(name)

# ---------------- geometry ----------------
def bez(p0, p1, p2, p3, n=12):
    pts = []
    for i in range(n + 1):
        t = i / n; u = 1 - t
        pts.append((u**3 * p0.x + 3 * u * u * t * p1.x + 3 * u * t * t * p2.x + t**3 * p3.x,
                    u**3 * p0.y + 3 * u * u * t * p1.y + 3 * u * t * t * p2.y + t**3 * p3.y))
    return pts

def as_circle(items):
    # 4 (or more) bezier segments forming a closed, round path -> CIRCLE
    if len(items) < 4 or any(it[0] != 'c' for it in items):
        return None
    pts = []
    for it in items:
        pts += bez(*it[1:5], n=6)
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
    r = [math.hypot(x - cx, y - cy) for x, y in pts]
    m = sum(r) / len(r)
    if m > 0 and max(abs(v - m) for v in r) / m < 0.03 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 0.02 * m + 0.1:
        return cx, cy, m
    return None

n_glyph = 0
TB = [t['box'] for t in ocr_texts]
for d in drawings:
    items = d['items']
    if not items:
        continue
    r = d['rect']
    # skip glyph outlines when we are OCR-ing text instead
    if ocr_texts and d.get('fill') is not None and r.width < 30 and r.height < 30 and d.get('color') is None:
        n_glyph += 1; continue
    if ocr_texts and r.width < 40 and r.height < 40:
        # stroked glyphs of text we already OCR'd -> drop to avoid double text
        if any(b[0] - 2 <= r.x0 and r.x1 <= b[2] + 2 and b[1] - 2 <= r.y0 and r.y1 <= b[3] + 2 for b in TB):
            n_glyph += 1; continue
    lay = layer_name(d); ensure(lay); att = {'layer': lay}
    c = as_circle(items)
    if c:
        msp.add_circle(P(c[0], c[1]), c[2] / 72 * R, dxfattribs=att); used[lay] += 1; continue
    # chain consecutive items into polylines where they connect
    chain = []
    def flush():
        if len(chain) >= 2:
            if len(chain) == 2:
                msp.add_line(P(*chain[0]), P(*chain[1]), dxfattribs=att)
            else:
                closed = math.hypot(chain[0][0] - chain[-1][0], chain[0][1] - chain[-1][1]) < 0.05
                msp.add_lwpolyline([P(*p) for p in (chain[:-1] if closed else chain)], close=closed, dxfattribs=att)
            used[lay] += 1
        chain.clear()
    for it in items:
        op = it[0]
        if op == 'l':
            p0, p1 = (it[1].x, it[1].y), (it[2].x, it[2].y)
            if chain and math.hypot(chain[-1][0] - p0[0], chain[-1][1] - p0[1]) < 0.05:
                chain.append(p1)
            else:
                flush(); chain += [p0, p1]
        elif op == 'c':
            pts = bez(*it[1:5])
            if chain and math.hypot(chain[-1][0] - pts[0][0], chain[-1][1] - pts[0][1]) < 0.05:
                chain += pts[1:]
            else:
                flush(); chain += pts
        elif op == 're':
            flush(); q = it[1]
            msp.add_lwpolyline([P(q.x0, q.y0), P(q.x1, q.y0), P(q.x1, q.y1), P(q.x0, q.y1)], close=True, dxfattribs=att)
            used[lay] += 1
        elif op == 'qu':
            flush(); q = it[1]
            msp.add_lwpolyline([P(q.ul.x, q.ul.y), P(q.ur.x, q.ur.y), P(q.lr.x, q.lr.y), P(q.ll.x, q.ll.y)], close=True, dxfattribs=att)
            used[lay] += 1
    flush()

# ---------------- text ----------------
ensure('PDF-TEXT')
n_text = 0
for s in spans:
    ang = math.degrees(math.atan2(-s['dir'][1], s['dir'][0]))
    e = msp.add_text(s['text'], height=s['size'] * 0.72 / 72 * R, rotation=ang, dxfattribs={'layer': 'PDF-TEXT'})
    e.set_placement(P(*s['origin']), align=TextEntityAlignment.LEFT); n_text += 1
for t in ocr_texts:
    e = msp.add_text(t['text'], height=t['h'] / 72 * R, rotation=t['rot'], dxfattribs={'layer': 'PDF-TEXT'})
    e.set_placement(P(t['x'], t['y']), align=TextEntityAlignment.LEFT); n_text += 1

out.saveas(a.out)
print(f'wrote {a.out}: {sum(used.values())} geometry entities on {len(used)} layers {dict(used)}, '
      f'{n_text} text ({"real PDF text" if spans else "OCR" if ocr_texts else "none"}), skipped {n_glyph} glyph outlines')
json.dump(dict(scale_real_in_per_paper_in=R, scale_source=scale_src, text_source='pdf' if spans else ('ocr' if ocr_texts else 'none'),
               layers=dict(used), n_text=n_text), open(os.path.splitext(a.out)[0] + '_report.json', 'w'), indent=1)

"""Find device symbols by example (template matching, 4 rotations) and link each to its nearest tag.
Usage: symbols.py <workdir> <symbols_config.json>
config: {"symbols":[{"name":..,"label":..,"box":[x0,y0,x1,y1],"threshold":0.6,"rotate":true}]}
Writes workdir/symbols.json
"""
import sys, os, json, re, subprocess, tempfile
import numpy as np, cv2

wd, cfgp = sys.argv[1], sys.argv[2]
cfg = json.load(open(cfgp))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pageimg import load as load_page
img = load_page(os.path.join(wd, 'upright.png'))
ink8 = (img < 128).astype(np.uint8)
ink = ink8  # full-res mask (uint8) for density/label checks
# match at half resolution: ~4x less memory and time; symbols are 50-90 px so stay well-defined
F = 0.5
small = cv2.resize(ink8.astype(np.float32), None, fx=F, fy=F, interpolation=cv2.INTER_AREA)
src = cv2.GaussianBlur(small, (0, 0), 1.0)
tags = json.load(open(os.path.join(wd, 'tags.json'))) if os.path.exists(os.path.join(wd, 'tags.json')) else []

def nms(hits, r):
    hits.sort(key=lambda h: -h['score'])
    keep = []
    for h in hits:
        if all((h['x'] - k['x']) ** 2 + (h['y'] - k['y']) ** 2 > r * r for k in keep):
            keep.append(h)
    return keep

vp = os.path.join(wd, 'vectors.json')
TEXTB = [t['box'] for t in json.load(open(vp))['texts'] if len(re.sub(r'[^A-Za-z0-9]', '', t['text'])) >= 3] if os.path.exists(vp) else []

def inside_tag(x, y):
    return any(b[0] - 3 <= x <= b[2] + 3 and b[1] - 3 <= y <= b[3] + 3 for b in (t['box'] for t in tags))

def on_text(x, y, w, h):
    # symbol window overlaps an OCR'd word/line -> almost always a letter, not a symbol
    for b in TEXTB:
        ox = min(b[2], x + w / 2) - max(b[0], x - w / 2); oy = min(b[3], y + h / 2) - max(b[1], y - h / 2)
        if ox > 0 and oy > 0 and ox * oy > 0.25 * w * h:
            return True
    return False

def ocr_region(X0, Y0, X1, Y1, psms=('8', '7'), thin=False):
    crop = img[max(0, Y0):Y1, max(0, X0):X1]
    if crop.size == 0:
        return []
    crop = cv2.resize(crop, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    _, crop = cv2.threshold(cv2.GaussianBlur(crop, (5, 5), 0), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if thin:
        crop = cv2.dilate(crop, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    crop = cv2.copyMakeBorder(crop, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
    out = []
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        cv2.imwrite(f.name, crop)
        for psm in psms:
            r = subprocess.run(['tesseract', f.name, '-', '--psm', psm, '-c',
                                'tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'],
                               capture_output=True, text=True)
            out.append(re.sub(r'[^A-Z0-9]', '', r.stdout.upper()))
    return out

def ed(a, b):
    d = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        p, d[0] = d[0], i
        for j, cb in enumerate(b, 1):
            p, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, p + (ca != cb))
    return d[-1]

def snap(reads, labels):
    from collections import Counter
    votes = Counter()
    for rd in reads:
        if not rd:
            continue
        ds = sorted((ed(rd, lab) - 0.01 * (len(lab) == len(rd)), lab) for lab in labels)
        e, lab = ds[0]
        if e > max(1, len(lab) // 2):
            continue
        if len(ds) > 1 and ds[1][0] - e < 0.5:      # ambiguous between two labels -> no vote
            continue
        votes[lab] += 2 if e <= 0 else 1
    return votes.most_common(1)[0][0] if votes else None

def read_label(h, rl):
    reads = []
    for fr in (rl['inner'], [0.08, 0.15, 0.92, 0.85], [0.22, 0.28, 0.78, 0.72]):
        X0 = int(h['x'] - h['w'] / 2 + fr[0] * h['w']); X1 = int(h['x'] - h['w'] / 2 + fr[2] * h['w'])
        Y0 = int(h['y'] - h['h'] / 2 + fr[1] * h['h']); Y1 = int(h['y'] - h['h'] / 2 + fr[3] * h['h'])
        reads += ocr_region(X0, Y0, X1, Y1)
        reads += ocr_region(X0, Y0, X1, Y1, psms=('8',), thin=True)
    return snap(reads, rl['labels']), '/'.join(reads)

def _old_read_label(h, rl):
    fx0, fy0, fx1, fy1 = rl['inner']
    X0 = int(h['x'] - h['w'] / 2 + fx0 * h['w']); X1 = int(h['x'] - h['w'] / 2 + fx1 * h['w'])
    Y0 = int(h['y'] - h['h'] / 2 + fy0 * h['h']); Y1 = int(h['y'] - h['h'] / 2 + fy1 * h['h'])
    crop = img[Y0:Y1, X0:X1]
    if crop.size == 0:
        return None, ''
    crop = cv2.resize(crop, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    _, crop = cv2.threshold(cv2.GaussianBlur(crop, (5, 5), 0), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    crop = cv2.copyMakeBorder(crop, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
    reads = []
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        cv2.imwrite(f.name, crop)
        for psm in ('8', '7'):
            r = subprocess.run(['tesseract', f.name, '-', '--psm', psm, '-c',
                                'tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'],
                               capture_output=True, text=True)
            reads.append(re.sub(r'[^A-Z0-9]', '', r.stdout.upper()))
    # closest known label (edit distance), if any is close enough
    def ed(a, b):
        d = list(range(len(b) + 1))
        for i, ca in enumerate(a, 1):
            p, d[0] = d[0], i
            for j, cb in enumerate(b, 1):
                p, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, p + (ca != cb))
        return d[-1]
    best = None
    for rd in reads:
        for lab in rl['labels']:
            e = ed(rd, lab)
            if e <= max(1, len(lab) // 2) and (best is None or e < best[0]):
                best = (e, lab)
    return (best[1] if best else None), '/'.join(reads)

def note_below(h, notes=None):
    # read the strip just under the symbol (e.g. '2MP', 'SPARE')
    reads = []
    for dx0, dx1, dy0, dy1 in ((0.75, 0.85, 1, 0.42), (0.7, 1.15, 3, 0.5), (0.4, 1.0, 0, 0.38)):
        X0, X1 = int(h['x'] - h['w'] * dx0), int(h['x'] + h['w'] * dx1)
        Y0, Y1 = int(h['y'] + h['h'] / 2 + dy0), int(h['y'] + h['h'] / 2 + dy1 * h['h'])
        reads += ocr_region(X0, Y0, X1, Y1, psms=('7', '8')) + ocr_region(X0, Y0, X1, Y1, psms=('7',), thin=True)
    if notes:
        return snap(reads, notes)
    reads = [r for r in reads if len(r) >= 2]
    return reads[0] if reads else None

def _old_note_below(h):
    bx0, bx1 = h['x'] - h['w'] * 0.8, h['x'] + h['w'] * 0.8
    top, bot = h['y'] + h['h'] / 2 - 4, h['y'] + h['h'] / 2 + h['h'] * 0.6
    for b, t in ((t['box'], t['text']) for t in json.load(open(vp))['texts']) if os.path.exists(vp) else []:
        cx = (b[0] + b[2]) / 2
        if bx0 <= cx <= bx1 and top <= b[1] <= bot:
            return t
    return None

out = []
for s in cfg['symbols']:
    x0, y0, x1, y1 = s['box']
    tpl = cv2.GaussianBlur(small[int(y0 * F):int(y1 * F), int(x0 * F):int(x1 * F)], (0, 0), 1.0)
    rots = [(0, tpl)]
    if s.get('rotate', True):
        rots += [(90, cv2.rotate(tpl, cv2.ROTATE_90_COUNTERCLOCKWISE)),
                 (180, cv2.rotate(tpl, cv2.ROTATE_180)),
                 (270, cv2.rotate(tpl, cv2.ROTATE_90_CLOCKWISE))]
    hits = []
    tdens = float(ink8[y0:y1, x0:x1].mean())
    for ang, t in rots:
        res = cv2.matchTemplate(src, t, cv2.TM_CCOEFF_NORMED)
        res[~np.isfinite(res)] = 0
        # ink density of each candidate window must resemble the example's
        dens = cv2.boxFilter(small, -1, (t.shape[1], t.shape[0]), normalize=True, anchor=(0, 0))
        dens = dens[:res.shape[0], :res.shape[1]]
        ok = (res >= s['threshold']) & (dens > 0.7 * tdens) & (dens < 1.35 * tdens)
        ys, xs = np.where(ok)
        for yy, xx in zip(ys, xs):
            cx, cy = (xx + t.shape[1] / 2) / F, (yy + t.shape[0] / 2) / F
            hits.append(dict(x=float(cx), y=float(cy), w=int(round(t.shape[1] / F)), h=int(round(t.shape[0] / F)),
                             rot=ang, score=float(res[yy, xx])))
        del res, dens, ok
    hits = nms(hits, 0.6 * max(tpl.shape) / F)
    hits = [h for h in hits if not inside_tag(h['x'], h['y']) and not on_text(h['x'], h['y'], h['w'], h['h'])]
    for h in hits:
        # nearest tag box (edge distance), within ~1.5 symbol widths' reach
        best, bd = None, 1e9
        for t in tags:
            b = t['box']
            dx = max(b[0] - h['x'], 0, h['x'] - b[2]); dy = max(b[1] - h['y'], 0, h['y'] - b[3])
            d = (dx * dx + dy * dy) ** 0.5
            if d < bd: best, bd = t, d
        h['tag'] = best['text'] if best is not None and bd <= s.get('link_px', 220) else None
        h.update(name=s['name'], label=s['label'])
        rl = s.get('read_label')
        if rl:
            h['type'], h['type_raw'] = read_label(h, rl)
            h['note'] = note_below(h, s.get('notes'))
    print(f"{s['name']}: {len(hits)} found, {sum(1 for h in hits if h['tag'])} linked to a tag")
    out += hits
json.dump(out, open(os.path.join(wd, 'symbols.json'), 'w'), indent=1)

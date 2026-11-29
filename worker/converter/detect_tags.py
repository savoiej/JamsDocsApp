"""Find boxed device tags (e.g. PM-4-3-34, SH1-1-1-41) on an upright 300-dpi scan and read them.
Usage: python3 -I detect_tags.py <workdir> <job.json>   (job.json: {"tag_formats": [...]})
Writes workdir/tags.json and workdir/tag_cells/*.png

Pipeline per cell: several preprocessing variants -> tesseract -> parse against tag grammar
-> vote. Confidence = share of variants agreeing with the winner.
"""
import sys, os, re, json, subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import numpy as np, cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tagfmt import TagFormats
wd = sys.argv[1]
FMT = TagFormats(json.load(open(sys.argv[2]))['tag_formats'])
from pageimg import load as load_page
img = load_page(os.path.join(wd, 'upright.png'))
H, W = img.shape
# ---------- 1. find tag cells: rectangular white holes enclosed by ink ----------
# Done in tiles (with a margin wider than any tag) so memory stays at one tile, not the whole sheet.
T, M = 2000, 450
cells = []
for ty in range(0, H, T):
    for tx in range(0, W, T):
        X0, Y0 = max(0, tx - M), max(0, ty - M)
        X1, Y1 = min(W, tx + T + M), min(H, ty + T + M)
        ink = (img[Y0:Y1, X0:X1] < 128).astype(np.uint8) * 255
        if not ink.any():
            continue
        cnts, hier = cv2.findContours(ink, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        if hier is None:
            continue
        for i, c in enumerate(cnts):
            if hier[0][i][3] == -1:
                continue
            x, y, w, h = cv2.boundingRect(c)
            if not (tx <= x + X0 < tx + T and ty <= y + Y0 < ty + T):   # each cell belongs to one tile
                continue
            if not (16 <= h <= 45 and 60 <= w <= 420 and w / h >= 2.5):
                continue
            if cv2.contourArea(c) / (w * h) < 0.80:
                continue
            # the frame must be solid ink on all four sides (rejects open leaders / "BRACED" notes)
            fr = ink[max(0, y - 3):y + h + 3, max(0, x - 3):x + w + 3] > 0
            sides = [fr[:3].mean(), fr[-3:].mean(), fr[:, :3].mean(), fr[:, -3:].mean()]
            if min(sides) < 0.6:
                continue
            inner = ink[y + 2:y + h - 2, x + 2:x + w - 2]
            fill = inner.mean() / 255
            if not (0.05 <= fill <= 0.55):
                continue
            cells.append([x + X0, y + Y0, w, h])
        del cnts, hier, ink
# merge cells split by a leader line crossing the tag (same row, touching)
cells.sort(key=lambda b: (b[1], b[0]))
merged = True
while merged:
    merged = False
    for i in range(len(cells)):
        for j in range(len(cells)):
            if i == j: continue
            a, b = cells[i], cells[j]
            if abs(a[1] - b[1]) <= 4 and abs(a[3] - b[3]) <= 4 and 0 <= b[0] - (a[0] + a[2]) <= 10:
                x0, y0 = a[0], min(a[1], b[1]); x1 = b[0] + b[2]; y1 = max(a[1] + a[3], b[1] + b[3])
                cells[i] = [x0, y0, x1 - x0, y1 - y0]; cells.pop(j); merged = True; break
        if merged: break
cells = [c for c in cells if c[2] / c[3] >= 3.0]
cells.sort(key=lambda b: (b[1] // 40, b[0]))
print('tag cells:', len(cells), flush=True)

# ---------- 2. grammar: per-job tag formats (see tagfmt.py) ----------
parse = FMT.parse

# ---------- 3. variants ----------
def variants(x, y, w, h):
    crop = img[y:y + h, x:x + w]
    out = []
    for fx in (3, 4, 5):
        g = cv2.resize(crop, None, fx=fx, fy=fx, interpolation=cv2.INTER_CUBIC)
        g = cv2.GaussianBlur(g, (2 * fx - 1, 2 * fx - 1), 0)
        _, b = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        for thin in (0, 1, 2):
            v = b
            if thin:
                # thin black strokes = dilate white
                v = cv2.dilate(b, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * thin * fx // 2 + 1,) * 2))
            out.append(cv2.copyMakeBorder(v, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255))
    return out

def tess(path, psm):
    r = subprocess.run(['tesseract', path, '-', '--psm', psm, '-c',
                        'tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-'],
                       capture_output=True, text=True)
    return r.stdout.strip()

os.makedirs(os.path.join(wd, 'tag_cells'), exist_ok=True)

def read_cell(idx):
    x, y, w, h = cells[idx]
    votes, raws = Counter(), []
    for j, v in enumerate(variants(x, y, w, h)):
        fn = os.path.join(wd, 'tag_cells', f'{idx:04d}_{j}.png')
        cv2.imwrite(fn, v)
        raw = tess(fn, '7')
        raws.append(raw)
        p = parse(raw)
        if p:
            votes[p] += 1
        os.remove(fn)
    n = len(raws)
    if votes:
        mc = votes.most_common(2)
        text, k = mc[0]
        k2 = mc[1][1] if len(mc) > 1 else 0
        conf = k / n
        status = 'ok' if (k >= 3 and k - k2 >= 2) else 'review'
    else:
        text, conf = (Counter(r for r in raws if r).most_common(1) or [('', 0)])[0][0], 0.0
        status = 'unread'
        # no text-like content at all -> not a tag (hatching, symbol gaps)
        lens = [len(re.sub(r'[^A-Z0-9]', '', r)) for r in raws if r]
        best_len = len(re.sub(r'[^A-Z0-9]', '', text))
        if max(lens, default=0) < 4 or best_len > 14:
            status = 'not_tag'
    return dict(id=idx, box=[x, y, x + w, y + h], text=text, conf=round(conf, 2),
                status=status, alts=[a for a, _ in votes.most_common(3)[1:]],
                votes=dict(votes), nvar=n)

with ThreadPoolExecutor(max_workers=int(os.environ.get("CONVERTER_JOBS", "2"))) as ex:
    tags = list(ex.map(read_cell, range(len(cells))))
tags = [t for t in tags if t['status'] != 'not_tag']
c = Counter(t['status'] for t in tags)
print('status:', dict(c), flush=True)
json.dump(tags, open(os.path.join(wd, 'tags.json'), 'w'), indent=1)

"""Raster floor plan -> vector primitives (JSON).
Usage: python3 -I vectorize.py <workdir>
Inputs in workdir: upright.png, ocr_h.tsv, ocr_v.tsv
Output: workdir/vectors.json
"""
import sys, os, csv, re, json, time
import numpy as np, cv2
from skimage.morphology import skeletonize
from skan import Skeleton

wd = sys.argv[1]
t0 = time.time()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pageimg import load as load_page
img = load_page(os.path.join(wd, 'upright.png'))
H, W = img.shape

# ---------------- OCR text ----------------
def load_tsv(path):
    with open(path) as f:
        rows = [r for r in csv.DictReader(f, delimiter='\t', quoting=csv.QUOTE_NONE)
                if r['level'] == '5' and r['text'] and r['text'].strip()]
    for r in rows:
        for k in ('left', 'top', 'width', 'height'):
            r[k] = int(r[k])
        r['conf'] = float(r['conf'])
        r['text'] = r['text'].strip()
    return rows

def word_ok(r, strict):
    t = r['text']
    if strict:
        return (r['conf'] >= 85 and len(t) >= 3 and
                sum(c.isalpha() for c in t) / len(t) >= 0.6 and t.upper() == t)
    return r['conf'] >= 60 and re.search(r'[A-Za-z0-9]', t) is not None

def group_lines(rows, strict):
    lines = {}
    for r in rows:
        if not word_ok(r, strict):
            continue
        key = (r['block_num'], r['par_num'], r['line_num'])
        lines.setdefault(key, []).append(r)
    out = []
    for ws in lines.values():
        ws.sort(key=lambda r: r['left'])
        # split line where words are far apart
        cur = [ws[0]]
        groups = []
        for w in ws[1:]:
            prev = cur[-1]
            gap = w['left'] - (prev['left'] + prev['width'])
            if gap > 2.5 * max(prev['height'], w['height']):
                groups.append(cur); cur = [w]
            else:
                cur.append(w)
        groups.append(cur)
        for g in groups:
            conf = np.mean([w['conf'] for w in g])
            if conf < (85 if strict else 70):
                continue
            x0 = min(w['left'] for w in g); y0 = min(w['top'] for w in g)
            x1 = max(w['left'] + w['width'] for w in g); y1 = max(w['top'] + w['height'] for w in g)
            hts = sorted(w['height'] for w in g)
            out.append(dict(text=' '.join(w['text'] for w in g), box=[x0, y0, x1, y1],
                            h=hts[len(hts) // 2], conf=round(float(conf), 1),
                            words=[[w['left'], w['top'], w['left'] + w['width'], w['top'] + w['height']] for w in g]))
    return out

texts = []
for t in group_lines(load_tsv(os.path.join(wd, 'ocr_h.tsv')), strict=False):
    if t['h'] > 120:  # giant boxes are usually misreads of graphics
        continue
    t['rot'] = 0
    texts.append(t)

# vertical pass: image was rotated 90deg clockwise; map back. (x',y') -> (x=y', y=H-1-x')
# (overlap with horizontal text is checked box-to-box: a full-page mask would cost 155 MB)
hboxes = [t['box'] for t in texts]
def overlap_frac(b):
    x0, y0, x1, y1 = b; area = max(1, (x1 - x0) * (y1 - y0)); cov = 0
    for h in hboxes:
        ox = min(x1, h[2]) - max(x0, h[0]); oy = min(y1, h[3]) - max(y0, h[1])
        if ox > 0 and oy > 0:
            cov += ox * oy
    return cov / area
for t in group_lines(load_tsv(os.path.join(wd, 'ocr_v.tsv')), strict=True):
    if t['h'] > 120:
        continue
    def mp(b):
        x0, y0, x1, y1 = b
        return [y0, H - 1 - x1, y1, H - 1 - x0]
    t['box'] = mp(t['box']); t['words'] = [mp(b) for b in t['words']]
    if overlap_frac(t['box']) > 0.2:
        continue
    t['rot'] = 90
    texts.append(t)
print(f'text lines: {len(texts)}  ({time.time()-t0:.0f}s)', flush=True)

# boxes to clear from the linework: OCR'd words (unless a long line runs through), tag cells, symbols
word_boxes = [[max(0, x0 - 2), max(0, y0 - 2), x1 + 2, y1 + 2] for t in texts for (x0, y0, x1, y1) in t['words']]
clear_boxes = []
tp = os.path.join(wd, 'tags.json')
if os.path.exists(tp):
    tb = [t['box'] for t in json.load(open(tp))]
    clear_boxes += tb
    # drop OCR text lines that sit inside tag cells (garbled duplicates)
    def inside(b):
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        return any(x0 - 4 <= cx <= x1 + 4 and y0 - 4 <= cy <= y1 + 4 for x0, y0, x1, y1 in tb)
    texts = [t for t in texts if not inside(t['box'])]
sp = os.path.join(wd, 'symbols.json')
if os.path.exists(sp):
    for h in json.load(open(sp)):
        x0, y0 = int(h['x'] - h['w'] / 2) + 2, int(h['y'] - h['h'] / 2) + 2
        clear_boxes.append([x0, y0, x0 + h['w'] - 4, y0 + h['h'] - 4])

lines, polys, circles = [], [], []
ANG = np.deg2rad(1.0)

def snap(p, q):
    (x0, y0), (x1, y1) = p, q
    dx, dy = x1 - x0, y1 - y0
    a = abs(np.arctan2(dy, dx))
    if a < ANG or abs(a - np.pi) < ANG:
        y = (y0 + y1) / 2; return (x0, y), (x1, y)
    if abs(a - np.pi / 2) < ANG:
        x = (x0 + x1) / 2; return (x, y0), (x, y1)
    return p, q

def boxes_in(boxes, X0, Y0, X1, Y1):
    for b in boxes:
        if b[2] > X0 and b[0] < X1 and b[3] > Y0 and b[1] < Y1:
            yield max(0, b[0] - X0), max(0, b[1] - Y0), min(X1, b[2]) - X0, min(Y1, b[3]) - Y0

# ---------------- tiles ----------------
# Each tile is processed with a margin so morphology, speck removal, distance and skeleton see their
# surroundings; only the skeleton inside the tile's own core is traced, so neighbouring tiles join up
# at the seams without duplicates. Memory stays at one tile instead of whole-sheet float arrays.
T, M = 2048, 80
HK = cv2.getStructuringElement(cv2.MORPH_RECT, (61, 1)); VK = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 61))
n_specks = n_paths = 0
for ty in range(0, H, T):
    for tx in range(0, W, T):
        cx0, cy0, cx1, cy1 = tx, ty, min(tx + T, W), min(ty + T, H)          # core
        X0, Y0, X1, Y1 = max(0, cx0 - M), max(0, cy0 - M), min(W, cx1 + M), min(H, cy1 + M)
        ink = (img[Y0:Y1, X0:X1] < 128).astype(np.uint8)
        if not ink.any():
            continue
        tmask = np.zeros_like(ink)
        for (a0, b0, a1, b1) in boxes_in(word_boxes, X0, Y0, X1, Y1):
            tmask[b0:b1, a0:a1] = 1
        # don't erase long lines that pass through text boxes: keep long H/V runs
        longlines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, HK) | cv2.morphologyEx(ink, cv2.MORPH_OPEN, VK)
        work = ink
        work[(tmask == 1) & (longlines == 0)] = 0
        del tmask, longlines
        for (a0, b0, a1, b1) in boxes_in(clear_boxes, X0, Y0, X1, Y1):
            work[b0:b1, a0:a1] = 0
        n, lab, stats, _ = cv2.connectedComponentsWithStats(work, connectivity=8)
        small = stats[:, cv2.CC_STAT_AREA] < 6; small[0] = False
        work[small[lab]] = 0; n_specks += int(small.sum()); del lab
        dist = cv2.distanceTransform(work, cv2.DIST_L2, 3)
        sk = skeletonize(work.astype(bool))
        # keep only this tile's core
        core = np.zeros_like(sk); core[cy0 - Y0:cy1 - Y0, cx0 - X0:cx1 - X0] = True
        sk &= core
        if sk.sum() < 2:
            continue
        S = Skeleton(sk)
        n_paths += S.n_paths
        for i in range(S.n_paths):
            rc = S.path_coordinates(i)  # (row, col) in tile coords
            if len(rc) < 2:
                continue
            xy = rc[:, ::-1].astype(np.float32) + np.array([X0, Y0], np.float32)
            seglen = float(np.sum(np.linalg.norm(np.diff(xy, axis=0), axis=1)))
            if seglen < 4:
                continue
            w = float(2 * np.median(dist[rc[:, 0], rc[:, 1]]))
            closed = np.linalg.norm(xy[0] - xy[-1]) < 2.0 and len(xy) > 12
            if closed:
                c = xy.mean(axis=0); r = np.linalg.norm(xy - c, axis=1)
                if r.mean() > 4 and r.std() / r.mean() < 0.06:
                    circles.append(dict(c=[float(c[0]), float(c[1])], r=float(r.mean()), w=w))
                    continue
            approx = cv2.approxPolyDP(xy.reshape(-1, 1, 2), 1.2, closed).reshape(-1, 2)
            if len(approx) == 2:
                p, q = snap(tuple(map(float, approx[0])), tuple(map(float, approx[1])))
                lines.append(dict(p=p, q=q, w=w, L=seglen))
            else:
                polys.append(dict(pts=approx.astype(float).tolist(), w=w, L=seglen, closed=bool(closed)))
        del S, sk, dist, work, ink, core
print(f'masked text, removed {n_specks} specks; {n_paths} skeleton paths ({time.time()-t0:.0f}s)', flush=True)
print(f'lines {len(lines)} polys {len(polys)} circles {len(circles)} ({time.time()-t0:.0f}s)', flush=True)
json.dump(dict(W=W, H=H, texts=texts, lines=lines, polys=polys, circles=circles),
          open(os.path.join(wd, 'vectors.json'), 'w'))

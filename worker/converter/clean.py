"""Make a clean floor plan from a converted scan: erase text, tags, symbols, loose leader lines,
heavy trade overlays and/or the border + title block, keeping the architecture.
Usage: clean.py <workdir> <options.json>
options: {"text":true, "tags":true, "symbols":true, "leaders":true, "heavy":false, "border":true,
          "symbol_max_px": 112}   # largest mark (pixels on the 300-dpi page) treated as a symbol;
                                  # convert.py sets it from "symbol_max_ft" and the drawing scale
Reads upright.npy, vectors.json (OCR text boxes), tags.json (if any).
Writes clean.png + clean.npy (same size as the page, so positions still line up) and clean_report.json.
Memory: works in tiles; the page is held once (~155 MB) plus one tile.
"""
import sys, os, json, time
import numpy as np, cv2
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pageimg import load as load_page, save as save_page

wd = sys.argv[1]
opt = json.load(open(sys.argv[2]))
t0 = time.time()
page = load_page(os.path.join(wd, 'upright.png'))
H, W = page.shape
out = np.array(page)                # writable copy: white = 255, ink = dark
rep = {}
SMAX = int(opt.get('symbol_max_px', 170))    # bigger closed shapes are kept (fixtures, furniture)

def erase_boxes(boxes, pad):
    n = 0
    for x0, y0, x1, y1 in boxes:
        out[max(0, y0 - pad):min(H, y1 + pad), max(0, x0 - pad):min(W, x1 + pad)] = 255; n += 1
    return n

vec = json.load(open(os.path.join(wd, 'vectors.json')))

# ---- 1. text the OCR read ----
if opt.get('text'):
    # a label in a small box (room numbers, sheet refs): find a solid frame just around the text and erase it too
    framed = 0
    src = np.asarray(page)
    for t in vec['texts']:
        x0, y0, x1, y1 = t['box']
        if (x1 - x0) > 900 or (y1 - y0) > 120:
            continue
        for p in range(3, 18, 2):
            X0, Y0, X1, Y1 = x0 - p, y0 - p, x1 + p, y1 + p
            if X0 < 2 or Y0 < 2 or X1 >= W - 2 or Y1 >= H - 2:
                break
            band = lambda a: (a < 128).max(axis=0 if a.shape[0] <= a.shape[1] else 1).mean()
            top, bot = src[Y0 - 2:Y0 + 2, X0:X1], src[Y1 - 2:Y1 + 2, X0:X1]
            lef, rig = src[Y0:Y1, X0 - 2:X0 + 2], src[Y0:Y1, X1 - 2:X1 + 2]
            if min(band(top), band(bot), band(lef), band(rig)) >= 0.75:
                out[Y0 - 4:Y1 + 4, X0 - 4:X1 + 4] = 255; framed += 1
                break
    rep['text_words'] = erase_boxes([w for t in vec['texts'] for w in t['words']], 4)
    rep['framed_labels'] = framed

# ---- 2. device tag boxes (frame included) ----
tp = os.path.join(wd, 'tags.json')
if opt.get('tags') and os.path.exists(tp):
    rep['tags'] = erase_boxes([t['box'] for t in json.load(open(tp))], 9)

# ---- 3. heavy strokes (cable tray, conduit, other trade overlays) ----
if opt.get('heavy'):
    # Use the traced strokes (vectors.json) and their measured widths: paint over each heavy one at its
    # own width plus a margin. Measuring thickness pixel by pixel would hollow out ordinary lines.
    thr = float(opt.get('heavy_min_px', 7))
    n = 0
    for l in vec['lines']:
        if l['w'] >= thr:
            cv2.line(out, tuple(int(round(v)) for v in l['p']), tuple(int(round(v)) for v in l['q']),
                     255, int(round(l['w'] + 6))); n += 1
    for pl in vec['polys']:
        if pl['w'] >= thr:
            cv2.polylines(out, [np.round(np.array(pl['pts'])).astype(np.int32)], pl['closed'], 255,
                          int(round(pl['w'] + 6))); n += 1
    for c in vec['circles']:
        if c['w'] >= thr:
            cv2.circle(out, (int(c['c'][0]), int(c['c'][1])), int(c['r']), 255, int(round(c['w'] + 6))); n += 1
    rep['heavy_strokes'] = n

# ---- 4. small isolated marks: leftover glyphs, symbols, loose leader lines ----
# Components are judged in tiles with a margin larger than anything we'd remove; a component that
# touches the margin edge is big and is kept.
if opt.get('text') or opt.get('symbols') or opt.get('leaders'):
    T, M = 2048, 700
    removed = {'glyphs': 0, 'symbols': 0, 'leaders': 0}
    for ty in range(0, H, T):
        for tx in range(0, W, T):
            X0, Y0, X1, Y1 = max(0, tx - M), max(0, ty - M), min(W, tx + T + M), min(H, ty + T + M)
            ink = (out[Y0:Y1, X0:X1] < 128).astype(np.uint8)
            if not ink.any():
                continue
            n, lab, st, cen = cv2.connectedComponentsWithStats(ink, connectivity=8)
            kill = np.zeros(n, bool)
            # glyph candidates for the text-run test
            hs = st[:, cv2.CC_STAT_HEIGHT]; ws = st[:, cv2.CC_STAT_WIDTH]
            xs = st[:, cv2.CC_STAT_LEFT]; ys = st[:, cv2.CC_STAT_TOP]; ar = st[:, cv2.CC_STAT_AREA]
            glyph = (hs >= 9) & (hs <= 70) & (ws >= 2) & (ws <= 90)
            gi = np.nonzero(glyph)[0]; gi = gi[gi > 0]
            for i in range(1, n):
                x, y, w, h, a = xs[i], ys[i], ws[i], hs[i], ar[i]
                cx, cy = cen[i]
                if not (tx <= cx + X0 < tx + T and ty <= cy + Y0 < ty + T):
                    continue                                       # judged by its own tile
                if x == 0 or y == 0 or x + w >= ink.shape[1] or y + h >= ink.shape[0]:
                    continue                                       # runs past the margin: big
                big = max(w, h)
                # dashes of dashed lines (grid, hidden, above-ceiling) are thin straight bits: keep them
                straight = min(w, h) <= 8 and big >= 12 and big >= 3 * min(w, h)
                if opt.get('text') and glyph[i]:
                    # a glyph with a same-size neighbour beside it (or above/below, for vertical text)
                    near = gi[(np.abs(hs[gi] - h) <= 0.5 * h + 2) & (gi != i)]
                    gx = np.maximum(xs[near] - (x + w), x - (xs[near] + ws[near]))
                    gy = np.maximum(ys[near] - (y + h), y - (ys[near] + hs[near]))
                    row = (gx <= 1.3 * h) & (gy < -0.4 * h)
                    col = (gy <= 1.3 * w + 4) & (gx < -0.4 * w) & (h < 2.2 * w)
                    if (row | col).any():
                        kill[i] = True; removed['glyphs'] += 1; continue
                if opt.get('symbols') and big <= SMAX and not straight:
                    kill[i] = True; removed['symbols'] += 1; continue
                if opt.get('leaders') and not straight and big <= 650 and a <= 0.12 * w * h + 600:
                    # thin, sparse, unattached lines -- but an outline that encloses space is a fixture
                    # or room feature, not a leader, so keep it
                    comp = (lab[y:y + h, x:x + w] == i).astype(np.uint8)
                    cs, hier = cv2.findContours(comp, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
                    holes = [cv2.contourArea(c) for c, hh in zip(cs, hier[0]) if hh[3] != -1] if hier is not None else []
                    if holes and max(holes) >= 400:
                        continue
                    kill[i] = True; removed['leaders'] += 1; continue
            if kill.any():
                a, b = ty - Y0, tx - X0
                sub = out[ty:min(ty + T, H), tx:min(tx + T, W)]
                k = kill[lab[a:a + sub.shape[0], b:b + sub.shape[1]]].astype(np.uint8)
                # include the soft grey edge around each mark, or it stays behind as a ghost outline
                k = cv2.dilate(k, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
                sub[(k > 0) & (sub < 250)] = 255
            del lab
    rep.update(removed)

# ---- 4b. symbols attached to lines, and labels OCR missed ----
# Set the long straight lines aside (walls, circuit runs, leaders); what's left are symbols and lettering
# sitting on those lines. Remove closed or solid small shapes (symbols) and word-shaped clusters of
# letter-sized marks (labels), then the lines come back untouched. Door swings are open arcs: kept.
if opt.get('symbols') or opt.get('text'):
    T, M = 2048, 220
    HK = cv2.getStructuringElement(cv2.MORPH_RECT, (61, 1)); VK = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 61))
    att = {'attached_symbols': 0, 'labels': 0}
    for ty in range(0, H, T):
        for tx in range(0, W, T):
            X0, Y0, X1, Y1 = max(0, tx - M), max(0, ty - M), min(W, tx + T + M), min(H, ty + T + M)
            ink = (out[Y0:Y1, X0:X1] < 128).astype(np.uint8)
            if not ink.any():
                continue
            lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, HK) | cv2.morphologyEx(ink, cv2.MORPH_OPEN, VK)
            lines = cv2.dilate(lines, np.ones((3, 3), np.uint8))
            rest = ink & (1 - lines)
            kill = np.zeros_like(ink)
            if opt.get('symbols'):
                n, lab, st, cen = cv2.connectedComponentsWithStats(rest, connectivity=8)
                for i in range(1, n):
                    x, y, w, h, a = st[i]
                    cx, cy = cen[i]
                    if not (tx <= cx + X0 < tx + T and ty <= cy + Y0 < ty + T):
                        continue
                    big = max(w, h)
                    if big > SMAX or big < 14:
                        continue
                    comp = (lab[y:y + h, x:x + w] == i).astype(np.uint8)
                    dens = a / float(w * h)
                    closed = False
                    if dens < 0.5:
                        # an enclosed hole of real size = a closed outline (triangle, circle, box)
                        cs, hier = cv2.findContours(comp, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
                        if hier is not None:
                            holes = [cv2.contourArea(c) for c, hh in zip(cs, hier[0]) if hh[3] != -1]
                            closed = bool(holes) and max(holes) >= 0.12 * w * h
                    solid = dens >= 0.5 and min(w, h) >= 12          # chunky filled mark, not a dash
                    if closed or solid:
                        kill[y:y + h, x:x + w] |= comp; att['attached_symbols'] += 1
                del lab
                # bold outlines still joined to a thin leader: thinning drops the leader, the outline stays
                op = cv2.morphologyEx(rest, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
                n, lab, st, cen = cv2.connectedComponentsWithStats(op, connectivity=8)
                for i in range(1, n):
                    x, y, w, h, a = st[i]
                    cx, cy = cen[i]
                    if not (tx <= cx + X0 < tx + T and ty <= cy + Y0 < ty + T):
                        continue
                    if not (30 <= max(w, h) <= max(40, int(SMAX * 1.4)) and min(w, h) >= 20):
                        continue
                    comp = (lab[y:y + h, x:x + w] == i).astype(np.uint8)
                    cs, hier = cv2.findContours(comp, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
                    if hier is None:
                        continue
                    holes = [cv2.contourArea(c) for c, hh in zip(cs, hier[0]) if hh[3] != -1]
                    if holes and max(holes) >= 0.15 * w * h:
                        g = cv2.dilate(comp, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
                        kill[y:y + h, x:x + w] |= g & rest[y:y + h, x:x + w]; att['attached_symbols'] += 1
                del lab
            if opt.get('text'):
                # letters merge into word blocks when closed horizontally (and, for vertical text, vertically)
                for kx, ky in ((17, 3), (3, 17)):
                    blk = cv2.morphologyEx(rest, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (kx, ky)))
                    n, lab, st, cen = cv2.connectedComponentsWithStats(blk, connectivity=8)
                    for i in range(1, n):
                        x, y, w, h, a = st[i]
                        cx, cy = cen[i]
                        if not (tx <= cx + X0 < tx + T and ty <= cy + Y0 < ty + T):
                            continue
                        short, long_ = (h, w) if kx > ky else (w, h)
                        if not (14 <= short <= 75 and long_ >= 1.6 * short and long_ <= 1400):
                            continue
                        sub = rest[y:y + h, x:x + w]
                        fill = sub.mean()
                        if not (0.12 <= fill <= 0.6):
                            continue
                        # several separate marks inside = letters, not one solid shape
                        nn = cv2.connectedComponents(sub, connectivity=8)[0] - 1
                        if nn >= 3:
                            kill[y:y + h, x:x + w] |= sub; att['labels'] += 1
                    del lab
            if kill.any():
                k = cv2.dilate(kill, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))) & (1 - lines)
                a, b = ty - Y0, tx - X0
                sub = out[ty:min(ty + T, H), tx:min(tx + T, W)]
                kk = k[a:a + sub.shape[0], b:b + sub.shape[1]]
                sub[(kk > 0) & (sub < 250)] = 255
    rep.update(att)

# ---- 4c. label frames left empty: small wide boxes that had writing inside and now don't ----
if opt.get('text'):
    T, M = 2048, 300
    src = np.asarray(page); n_empty = 0
    for ty in range(0, H, T):
        for tx in range(0, W, T):
            X0, Y0, X1, Y1 = max(0, tx - M), max(0, ty - M), min(W, tx + T + M), min(H, ty + T + M)
            ink = (out[Y0:Y1, X0:X1] < 128).astype(np.uint8)
            if not ink.any():
                continue
            cs, hier = cv2.findContours(ink, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
            if hier is None:
                continue
            for c, hh in zip(cs, hier[0]):
                if hh[3] == -1:
                    continue                                   # only holes
                x, y, w, h = cv2.boundingRect(c)
                gx, gy = x + X0, y + Y0
                if not (tx <= gx + w / 2 < tx + T and ty <= gy + h / 2 < ty + T):
                    continue
                if not (16 <= h <= 60 and 40 <= w <= 300 and w >= 1.6 * h):
                    continue
                if cv2.contourArea(c) < 0.85 * w * h:
                    continue                                   # must be a clean rectangle
                inner_now = ink[y + 2:y + h - 2, x + 2:x + w - 2]
                inner_was = src[gy + 2:gy + h - 2, gx + 2:gx + w - 2] < 128
                if inner_now.size and inner_now.mean() <= 0.01 and inner_was.mean() >= 0.04:
                    out[gy - 7:gy + h + 7, gx - 7:gx + w + 7] = 255; n_empty += 1
    rep['empty_label_frames'] = n_empty

# ---- 5. border and title block: blank everything outside the drawing frame ----
if opt.get('border'):
    # Sheet frames and title-block dividers run almost the full sheet but are often broken in scans,
    # so judge lines by how much of each column/row is dark (at 1/8 size), not by unbroken length.
    k = 8
    small = (cv2.resize(out if not opt.get('text') else np.array(page), (W // k, H // k),
                        interpolation=cv2.INTER_AREA) < 200).astype(np.uint8)
    h_, w_ = small.shape
    cf = cv2.dilate(small, np.ones((1, 3), np.uint8)).mean(0)
    rf = cv2.dilate(small, np.ones((3, 1), np.uint8)).mean(1)

    def edge(prof, lo, hi, outer_is_low, floor):
        """Inner side of the outermost strong line in prof[lo:hi], or None."""
        seg = prof[lo:hi]
        if not len(seg) or seg.max() < floor:
            return None
        strong = np.nonzero(seg >= max(floor, 0.8 * seg.max()))[0] + lo
        i = strong.min() if outer_is_low else strong.max()
        step = 1 if outer_is_low else -1
        while 0 <= i + step < len(prof) and prof[i + step] >= 0.6 * prof[i]:   # walk across the line
            i += step
        return i + 2 * step

    x0 = edge(cf, 0, int(w_ * 0.10), True, 0.45)
    x1 = edge(cf, int(w_ * 0.80), int(w_ * 0.99), False, 0.45)        # title block divider / right frame
    y0 = edge(rf, 0, int(h_ * 0.10), True, 0.35)
    y1 = edge(rf, int(h_ * 0.90), h_, False, 0.35)
    X0 = (x0 or 0) * k; X1 = (x1 or w_) * k; Y0 = (y0 or 0) * k; Y1 = (y1 or h_) * k
    if X1 - X0 > W * 0.4 and Y1 - Y0 > H * 0.4:
        out[:Y0, :] = 255; out[Y1:, :] = 255; out[:, :X0] = 255; out[:, X1:] = 255
        rep['drawing_area_px'] = [int(X0), int(Y0), int(X1), int(Y1)]
    else:
        rep['drawing_area_px'] = None

cv2.imwrite(os.path.join(wd, 'clean.png'), out)
save_page(os.path.join(wd, 'clean.png'), out)
rep['seconds'] = round(time.time() - t0, 1)
json.dump(rep, open(os.path.join(wd, 'clean_report.json'), 'w'))
print('clean:', rep)

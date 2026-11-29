"""Read drawing scale from a graphic scale bar (labels like 0, 4', 8', 16') in OCR output.

Each numeric label at distance dx (px) from the '0' label gives px-per-foot = dx / value.
That is converted to R = real inches per paper inch and snapped to the nearest standard
scale; labels vote, so one or two OCR misreads don't throw the result.
"""
import csv, re
from collections import Counter

STANDARD = {  # R (real in per paper in) -> label
    384: '1/32"=1\'-0"', 192: '1/16"=1\'-0"', 128: '3/32"=1\'-0"', 96: '1/8"=1\'-0"', 64: '3/16"=1\'-0"',
    48: '1/4"=1\'-0"', 32: '3/8"=1\'-0"', 24: '1/2"=1\'-0"', 16: '3/4"=1\'-0"', 12: '1"=1\'-0"',
    8: '1-1/2"=1\'-0"', 4: '3"=1\'-0"',
    120: '1"=10\'', 240: '1"=20\'', 360: '1"=30\'', 480: '1"=40\'', 600: '1"=50\'', 720: '1"=60\'', 1200: '1"=100\'',
}


def read_words(tsv):
    out = []
    with open(tsv) as f:
        for r in csv.DictReader(f, delimiter='\t', quoting=csv.QUOTE_NONE):
            if r['level'] == '5' and (r['text'] or '').strip():
                out.append(dict(t=r['text'].strip(), x=int(r['left']), y=int(r['top']), w=int(r['width']),
                                h=int(r['height']), c=float(r['conf'])))
    return out


def find_scale(tsv, dpi=300, img_path=None):
    """-> (R, description) or (None, reason). With img_path, re-reads the strip beside each
    'SCALE' note with a digits-only OCR pass when the page-wide OCR didn't resolve the bar."""
    R, why = _vote(read_words(tsv), dpi)
    if R or not img_path:
        return R, why
    import cv2, subprocess, tempfile, os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from pageimg import load as load_page
    im = load_page(img_path)
    for s in [w for w in read_words(tsv) if 'SCALE' in w['t'].upper()]:
        x0, y0 = max(0, s['x'] - 50), max(0, s['y'] - 80)
        x1, y1 = min(im.shape[1], s['x'] + 2200), min(im.shape[0], s['y'] + 220)
        crop = cv2.resize(im[y0:y1, x0:x1], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        with tempfile.TemporaryDirectory() as td:
            fn = os.path.join(td, 'c.png'); cv2.imwrite(fn, crop)
            subprocess.run(['tesseract', fn, os.path.join(td, 'o'), '--psm', '11', '-c',
                            "tessedit_char_whitelist=0123456789'SCALE", 'tsv'], capture_output=True)
            ws = read_words(os.path.join(td, 'o.tsv'))
        for w in ws:   # back to page pixels
            w.update(x=w['x'] / 2 + x0, y=w['y'] / 2 + y0, w=w['w'] / 2, h=w['h'] / 2)
        ws.append(dict(s))
        R, why2 = _vote(ws, dpi)
        if R:
            return R, why2 + ' [re-read]'
    return None, why


def _vote(words, dpi):
    """Every pair of numeric labels on one baseline votes for a standard scale."""
    scale_words = [w for w in words if 'SCALE' in w['t'].upper()]
    labs = []
    for w in words:
        m = re.fullmatch(r"(\d{1,3})['’!]?", w['t'])
        if m:
            labs.append(dict(w, v=int(m.group(1)), cx=w['x'] + w['w'] / 2))
    best = None
    def near_scale(w):
        return any(abs(sw['y'] - w['y']) < 250 and -300 < w['x'] - sw['x'] < 2000 for sw in scale_words)
    if scale_words:   # a SCALE note exists: only labels beside it can be the bar (not grid numbers)
        labs = [l for l in labs if near_scale(l)]
    for i, A in enumerate(labs):
        votes, used = Counter(), set()
        for B in labs:
            if B is A or B['v'] <= A['v'] or abs(B['y'] - A['y']) > 12 or abs(B['h'] - A['h']) > 12:
                continue
            dx = B['cx'] - A['cx']
            if not (40 < dx < 2500):
                continue
            R = 12 * dpi / (dx / (B['v'] - A['v']))       # real inches per paper inch
            std = min(STANDARD, key=lambda s: abs(s - R) / s)
            if abs(std - R) / std <= 0.04:
                votes[std] += 1; used.add(f"{A['t']}->{B['t']}")
        if not votes:
            continue
        std, n = votes.most_common(1)[0]
        near = near_scale(A)
        score = n + (1 if near else 0)
        if best is None or score > best[0]:
            best = (score, std, n, near, sorted(used))
    if best is None:
        return None, 'no graphic scale bar found'
    score, std, n, near, used = best
    if (n < 2 and not near) or (not scale_words and n < 3):
        return None, f'scale bar unclear ({used})'
    return float(std), f'graphic scale bar ({STANDARD[std]}; label pairs {", ".join(used)})'


if __name__ == '__main__':
    import sys
    print(find_scale(sys.argv[1]))

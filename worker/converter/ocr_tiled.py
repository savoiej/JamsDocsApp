"""Tiled, parallel OCR for very large sheets. Output is a Tesseract-style TSV (word rows only) so the
rest of the pipeline is unchanged.
Usage: ocr_tiled.py <image.png> <out_base> [--tile 2400] [--overlap 200] [--jobs N]
Writes <out_base>.tsv
Words in the overlap strips are kept once: each word belongs to the tile whose core (tile minus
half the overlap) contains the word's centre.
"""
import sys, os, csv, argparse, subprocess, tempfile
from concurrent.futures import ThreadPoolExecutor
import cv2

ap = argparse.ArgumentParser()
ap.add_argument('img'); ap.add_argument('out')
ap.add_argument('--tile', type=int, default=2400); ap.add_argument('--overlap', type=int, default=200)
ap.add_argument("--jobs", type=int, default=int(os.environ.get("CONVERTER_JOBS", "2")))
a = ap.parse_args()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pageimg import load as load_page
im = load_page(a.img)
H, W = im.shape
T, O = a.tile, a.overlap
xs = list(range(0, max(W - O, 1), T - O)); ys = list(range(0, max(H - O, 1), T - O))
tiles = [(x, y, min(x + T, W), min(y + T, H)) for y in ys for x in xs]
tmp = tempfile.mkdtemp(prefix='ocrt_')
FIELDS = ['level', 'page_num', 'block_num', 'par_num', 'line_num', 'word_num', 'left', 'top', 'width', 'height', 'conf', 'text']

def run(i):
    x0, y0, x1, y1 = tiles[i]
    crop = im[y0:y1, x0:x1]
    if (crop < 128).mean() < 0.002:          # blank tile
        return i, []
    fn = os.path.join(tmp, f't{i}.png'); cv2.imwrite(fn, crop)
    env = dict(os.environ, OMP_THREAD_LIMIT='1')
    subprocess.run(['tesseract', fn, os.path.join(tmp, f't{i}'), '--psm', '11', 'tsv'], capture_output=True, env=env)
    rows = []
    with open(os.path.join(tmp, f't{i}.tsv')) as f:
        for r in csv.DictReader(f, delimiter='\t', quoting=csv.QUOTE_NONE):
            if r['level'] != '5' or not (r['text'] or '').strip():
                continue
            l, t, w, h = int(r['left']) + x0, int(r['top']) + y0, int(r['width']), int(r['height'])
            cx, cy = l + w / 2, t + h / 2
            # core region of this tile
            cx0 = x0 + (O / 2 if x0 > 0 else 0); cx1 = x1 - (O / 2 if x1 < W else 0)
            cy0 = y0 + (O / 2 if y0 > 0 else 0); cy1 = y1 - (O / 2 if y1 < H else 0)
            if not (cx0 <= cx < cx1 and cy0 <= cy < cy1):
                continue
            r.update(left=l, top=t, block_num=f"{i}_{r['block_num']}")
            rows.append(r)
    return i, rows

with ThreadPoolExecutor(a.jobs) as ex:
    res = dict(ex.map(run, range(len(tiles))))
with open(a.out + '.tsv', 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=FIELDS, delimiter='\t', quoting=csv.QUOTE_NONE, escapechar='\\', extrasaction='ignore')
    w.writeheader()
    for i in range(len(tiles)):
        for r in res[i]:
            w.writerow(r)
print(f'{len(tiles)} tiles, {sum(len(v) for v in res.values())} words')

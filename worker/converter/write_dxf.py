"""vectors.json -> layered DXF (real-world inches).
Usage: python3 -I write_dxf.py <workdir> <out.dxf> <scale_in_per_px> <underlay_png_name>
"""
import sys, os, json, re
from collections import defaultdict
import ezdxf
from ezdxf.enums import TextEntityAlignment

wd, out, S, underlay = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4]
v = json.load(open(os.path.join(wd, 'vectors.json')))
W, H = v['W'], v['H']

def P(x, y):
    return (x * S, (H - y) * S)

doc = ezdxf.new('R2018', setup=True)
doc.units = ezdxf.units.IN
doc.header['$INSUNITS'] = 1
doc.header['$MEASUREMENT'] = 0
msp = doc.modelspace()

LAYERS = {
    'SCAN-UNDERLAY': dict(color=8),
    'LINES-HEAVY': dict(color=1, lineweight=70),   # cable tray, heavy walls
    'LINES-MEDIUM': dict(color=3, lineweight=35),
    'LINES-LIGHT': dict(color=7, lineweight=18),
    'DETAIL-SMALL': dict(color=252, lineweight=13),  # symbol fragments, unread text
    'CIRCLES': dict(color=4, lineweight=25),
    'TEXT-OCR': dict(color=2),
    'DEVICE-TAGS': dict(color=6),          # confident reads
    'DEVICE-TAGS-REVIEW': dict(color=30),  # low-confidence / unread: check against underlay
    'DEVICES': dict(color=5, lineweight=35),          # recognized symbols as blocks
    'DEVICES-REVIEW': dict(color=30, lineweight=35),  # symbol found but type unsure
}
for name, a in LAYERS.items():
    lay = doc.layers.add(name, color=a['color'])
    if 'lineweight' in a:
        lay.dxf.lineweight = a['lineweight']

def layer_for(w, L):
    if L < 15:
        return 'DETAIL-SMALL'
    if w >= 7:
        return 'LINES-HEAVY'
    if w >= 4:
        return 'LINES-MEDIUM'
    return 'LINES-LIGHT'

# ---- merge collinear horizontal / vertical segments per layer ----
buckets = defaultdict(list)  # (layer, 'h'/'v', coord) -> [(a,b)]
others = []
for l in v['lines']:
    lay = layer_for(l['w'], l['L'])
    (x0, y0), (x1, y1) = l['p'], l['q']
    if lay != 'DETAIL-SMALL' and y0 == y1:
        buckets[(lay, 'h', round(y0))].append((min(x0, x1), max(x0, x1)))
    elif lay != 'DETAIL-SMALL' and x0 == x1:
        buckets[(lay, 'v', round(x0))].append((min(y0, y1), max(y0, y1)))
    else:
        others.append((lay, l['p'], l['q']))

n_merged = 0
for (lay, o, c), segs in buckets.items():
    segs.sort()
    cur = list(segs[0])
    merged = []
    for a, b in segs[1:]:
        if a <= cur[1] + 3:
            cur[1] = max(cur[1], b)
        else:
            merged.append(cur); cur = [a, b]
    merged.append(cur)
    for a, b in merged:
        n_merged += 1
        if o == 'h':
            msp.add_line(P(a, c), P(b, c), dxfattribs={'layer': lay})
        else:
            msp.add_line(P(c, a), P(c, b), dxfattribs={'layer': lay})

for lay, p, q in others:
    msp.add_line(P(*p), P(*q), dxfattribs={'layer': lay})

for pl in v['polys']:
    lay = layer_for(pl['w'], pl['L'])
    msp.add_lwpolyline([P(x, y) for x, y in pl['pts']], close=pl['closed'], dxfattribs={'layer': lay})

for c in v['circles']:
    msp.add_circle(P(*c['c']), c['r'] * S, dxfattribs={'layer': 'CIRCLES'})

_sp = os.path.join(wd, 'symbols.json')
_sym = json.load(open(_sp)) if os.path.exists(_sp) else []
def _in_sym(b):
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return any(abs(cx - h['x']) <= h['w'] / 2 and abs(cy - h['y']) <= h['h'] / 2 for h in _sym)
for t in v['texts']:
    if _in_sym(t['box']):
        continue
    x0, y0, x1, y1 = t['box']
    h = t['h'] * S * 0.85
    if t['rot'] == 0:
        ins = P(x0, y1)
    else:
        ins = P(x1, y1)  # bottom-to-top text: baseline along right edge? use left side of glyph baseline
        ins = P(x1 - 0, y1)
    e = msp.add_text(t['text'], height=h, rotation=t['rot'], dxfattribs={'layer': 'TEXT-OCR', 'style': 'OpenSans'})
    e.set_placement(ins, align=TextEntityAlignment.LEFT)

# ---- device tags ----
import csv
tp = os.path.join(wd, 'tags.json')
rows = []
if os.path.exists(tp):
    for t in json.load(open(tp)):
        x0, y0, x1, y1 = t['box']
        lay = 'DEVICE-TAGS' if t['status'] == 'ok' else 'DEVICE-TAGS-REVIEW'
        label = t['text'] if t['status'] != 'unread' else '??'
        h = (y1 - y0) * S * 0.62
        e = msp.add_text(label, height=h, dxfattribs={'layer': lay, 'style': 'OpenSans'})
        e.set_placement(P(x0 + (y1 - y0) * 0.2, (y0 + y1) / 2), align=TextEntityAlignment.MIDDLE_LEFT)
        cx, cy = P((x0 + x1) / 2, (y0 + y1) / 2)
        m = re.match(r'^([A-Z])([HM])', t['text'] or '')
        rows.append(dict(tag=label if t['status'] != 'unread' else '', status=t['status'], confidence=t['conf'],
                         type_letter=m.group(1) if m else '', series=m.group(2) if m else '',
                         x_ft=round(cx / 12, 2), y_ft=round(cy / 12, 2),
                         alternates=' / '.join(t.get('alts', [])), cell_id=t['id']))
    with open(os.path.splitext(out)[0] + '_device_tags.csv', 'w', newline='') as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        wr.writeheader(); wr.writerows(sorted(rows, key=lambda r: (r['status'] != 'ok', r['tag'])))

# ---- recognized symbols -> blocks with attributes ----
sp = os.path.join(wd, 'symbols.json')
dev_rows = []
if os.path.exists(sp):
    syms = json.load(open(sp))
    def make_block(name, kind, label):
        if name in doc.blocks:
            return
        b = doc.blocks.new(name)
        if kind == 'camera':          # box + circle + type text, unit size 1 = symbol width
            b.add_lwpolyline([(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)], close=True)
            b.add_circle((0, 0), 0.38)
            if label:
                t = b.add_text(label, height=0.22, dxfattribs={'style': 'OpenSans'})
                t.set_placement((0, 0), align=TextEntityAlignment.MIDDLE_CENTER)
        else:                          # ceiling drop: stem + filled triangle
            b.add_line((0, 0.5), (0, 0.05))
            b.add_solid([(-0.35, 0.05), (0.35, 0.05), (0, -0.5)])
        for tag, y in (('TAG', -0.75), ('TYPE', -0.95), ('NOTE', -1.15)):
            b.add_attdef(tag, (0.6, y), dxfattribs={'height': 0.12, 'invisible': tag != 'TAG'})
    for i, h in enumerate(syms):
        if h['name'] == 'camera':
            typ = h.get('type'); bname = f"CAM-{typ}" if typ else 'CAM-UNKNOWN'
            make_block(bname, 'camera', typ or '?')
            lay = 'DEVICES' if typ else 'DEVICES-REVIEW'
        else:
            typ = 'DROP'; bname = 'CEILING-DROP'; make_block(bname, 'drop', None); lay = 'DEVICES'
        size = max(h['w'], h['h']) * S
        rot = {0: 0, 90: 90, 180: 180, 270: 270}.get(h.get('rot', 0), 0)
        ref = msp.add_blockref(bname, P(h['x'], h['y']),
                               dxfattribs={'layer': lay, 'xscale': size, 'yscale': size, 'rotation': rot})
        ref.add_auto_attribs({'TAG': h.get('tag') or '', 'TYPE': typ or 'UNKNOWN', 'NOTE': h.get('note') or ''})
        cx, cy = P(h['x'], h['y'])
        dev_rows.append(dict(device=h['label'].split(' (')[0], type=typ or 'UNKNOWN', note=h.get('note') or '',
                             tag=h.get('tag') or '', status='ok' if typ else 'review',
                             match_score=round(h['score'], 2), x_ft=round(cx / 12, 2), y_ft=round(cy / 12, 2)))
    with open(os.path.splitext(out)[0] + '_devices.csv', 'w', newline='') as f:
        wr = csv.DictWriter(f, fieldnames=list(dev_rows[0].keys()))
        wr.writeheader(); wr.writerows(sorted(dev_rows, key=lambda r: (r['device'], r['type'], r['tag'])))

# ---- scan underlay (external image, same folder as DXF) ----
idef = doc.add_image_def(filename=underlay, size_in_pixel=(W, H))
img = msp.add_image(idef, insert=(0, 0), size_in_units=(W * S, H * S), dxfattribs={'layer': 'SCAN-UNDERLAY'})
doc.layers.get('SCAN-UNDERLAY').off()  # user toggles it on to compare

doc.saveas(out)
counts = defaultdict(int)
for e in msp:
    counts[(e.dxftype(), e.dxf.layer)] += 1
print('hv merged lines:', n_merged, 'other lines:', len(others))
for k in sorted(counts):
    print(k, counts[k])
print('extents (ft):', round(W * S / 12, 1), 'x', round(H * S / 12, 1))

"""Use drawing context to correct and re-score tag reads.
Usage: context_fix.py <workdir> <job.json>   (reads/writes workdir/tags.json; keeps OCR result in 'ocr_text')

Signals:
  * stacks: tag cells stacked directly on top of each other usually share the middle
    segment (e.g. 'H1-1-5') and their last numbers run in sequence.
  * uniqueness: a tag ID should appear once per sheet.
  * OCR votes from the preprocessing variants.
Candidates per cell = OCR-parsed reads + single-digit swaps among confusable digits.
"""
import sys, os, re, json, math, itertools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tagfmt import TagFormats, split as _split
wd = sys.argv[1]
FMT = TagFormats(json.load(open(sys.argv[2]))['tag_formats'])
tags = json.load(open(os.path.join(wd, 'tags.json')))
CONF = {'5': '6', '6': '584', '8': '693', '9': '8', '3': '86', '0': '8', '4': '16', '1': '4'}
LETTER_CONF = {'V': 'W', 'W': 'V', 'S': 'B', 'B': 'S', 'P': 'F'}
def split(t):
    return _split(t) if FMT.valid(t) else None

# ---- candidates ----
for t in tags:
    t.setdefault('ocr_text', t['text']); t.setdefault('ocr_status', t['status'])
    v = t.get('votes', {})
    cands = {c: n for c, n in v.items() if split(c)}
    for c in list(cands):
        for i, ch in enumerate(c):
            if i == 0 and ch in LETTER_CONF:
                for alt in LETTER_CONF[ch]:
                    s = alt + c[1:]
                    if split(s) and s not in cands:
                        cands[s] = 0.02
            if ch in CONF and i >= 1:
                for alt in CONF[ch]:
                    s = c[:i] + alt + c[i + 1:]
                    if split(s) and s not in cands:
                        cands[s] = 0.25 * cands[c] / max(1, t.get('nvar', 9)) * 9 * 0.1
    t['_c'] = cands

# ---- stacks: vertically adjacent cells, same left edge ----
idx = sorted(range(len(tags)), key=lambda i: (tags[i]['box'][0], tags[i]['box'][1]))
nb = {i: [] for i in range(len(tags))}
for a in range(len(tags)):
    A = tags[a]['box']
    for b in range(len(tags)):
        if a == b: continue
        B = tags[b]['box']
        if abs(A[0] - B[0]) <= 10 and 0 <= B[1] - A[3] <= 10:   # b directly below a
            nb[a].append((b, +1)); nb[b].append((a, -1))

def chain(i):  # all cells in i's stack with their offsets
    seen = {i: 0}; todo = [i]
    while todo:
        k = todo.pop()
        for j, d in nb[k]:
            if j not in seen:
                seen[j] = seen[k] + d; todo.append(j)
    return seen

stacks = {}
for i in range(len(tags)):
    s = chain(i); key = tuple(sorted(s)); stacks[i] = s

# ---- sheet-wide priors: how common is this middle segment / type letter? ----
from collections import Counter
MID, TYP = Counter(), Counter()
for t in tags:
    if t['_c']:
        top = max(t['_c'], key=lambda c: t['_c'][c]); p = split(top)
        MID[p[1]] += 1; TYP[p[0]] += 1

def prior(c):
    p = split(c)
    return 0.6 * math.log1p(MID[p[1]]) + 0.4 * math.log1p(TYP[p[0]])

def ocr_score(t, c):
    n = t['_c'].get(c, 0)
    return math.log1p(n) if n >= 1 else n   # generated swaps score < 0.3

choice = {i: (max(t['_c'], key=lambda c: t['_c'][c]) if t['_c'] else None) for i, t in enumerate(tags)}

def ctx_score(i, c):
    sc = 0.0; p = split(c)
    for j, off in stacks[i].items():
        if j == i or choice[j] is None: continue
        q = split(choice[j]); rel = off - stacks[i][i]
        if not q: continue
        if q[1] == p[1]:
            sc += 0.8
            if abs(q[2] - p[2]) == abs(rel): sc += 1.0
            elif abs(q[2] - p[2]) <= 2 * abs(rel) + 1: sc += 0.3
    dup = sum(1 for j, d in choice.items() if j != i and d == c)
    return sc - 1.5 * dup + prior(c) - 1.2

for it in range(6):
    changed = 0
    for i, t in enumerate(tags):
        if not t['_c']: continue
        best = max(t['_c'], key=lambda c: ocr_score(t, c) + ctx_score(i, c))
        if best != choice[i]:
            choice[i] = best; changed += 1
    if not changed: break

# ---- final status ----
for i, t in enumerate(tags):
    c = choice[i]
    if c is None:
        t.pop('_c'); continue
    scores = sorted(((ocr_score(t, x) + ctx_score(i, x), x) for x in t['_c']), reverse=True)
    margin = scores[0][0] - (scores[1][0] if len(scores) > 1 else -5)
    votes = t['_c'].get(c, 0); ctx = ctx_score(i, c)
    t['text'] = c
    t['context'] = round(ctx, 2); t['margin'] = round(margin, 2)
    seq_ok = ctx >= 1.8     # agrees with a stack neighbour on middle + sequence
    if votes >= 3 and margin >= 1.0 and ctx >= 0:
        t['status'] = 'ok'
    elif votes >= 1 and seq_ok and margin >= 0.8:
        t['status'] = 'ok'
    else:
        t['status'] = 'review'
    t['alts'] = [x for _, x in scores[1:3]]
    t.pop('_c')
json.dump(tags, open(os.path.join(wd, 'tags.json'), 'w'), indent=1)
from collections import Counter
print('after context:', dict(Counter(t['status'] for t in tags)),
      'changed:', sum(1 for t in tags if t['text'] != t['ocr_text']))

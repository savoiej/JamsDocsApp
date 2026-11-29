"""Second opinion from a vision model on tags still flagged for review.  (OPTIONAL - needs ANTHROPIC_API_KEY)
Usage: vision_review.py <workdir> <job.json> [--model claude-sonnet-5-5]

Sends each flagged tag crop (with its OCR candidates and the job's tag formats) to the Claude API
and asks for the exact text. A tag becomes 'ok' only if the model's answer is a valid tag AND agrees
with one of the OCR candidates; otherwise it stays in review with the model's answer added as an
alternate. Writes back to workdir/tags.json. Not yet exercised against the live API.
"""
import sys, os, json, base64, argparse, urllib.request
import cv2

ap = argparse.ArgumentParser(); ap.add_argument('wd'); ap.add_argument('job')
ap.add_argument('--model', default='claude-sonnet-5-5'); a = ap.parse_args()
key = os.environ.get('ANTHROPIC_API_KEY')
if not key:
    print('ANTHROPIC_API_KEY not set - skipping vision review'); sys.exit(0)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tagfmt import TagFormats
job = json.load(open(a.job)); FMT = TagFormats(job['tag_formats'])
from pageimg import load as load_page
img = load_page(os.path.join(a.wd, 'upright.png'))
tags = json.load(open(os.path.join(a.wd, 'tags.json')))

def ask(crop_png, cands):
    body = {
        'model': a.model, 'max_tokens': 50,
        'messages': [{'role': 'user', 'content': [
            {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png',
                                         'data': base64.b64encode(crop_png).decode()}},
            {'type': 'text', 'text':
                'This is one device tag cropped from a scanned engineering drawing. '
                f'Tags follow these formats (# = digit, [..] = one of): {job["tag_formats"]}. '
                f'OCR suggestions, possibly wrong: {cands}. '
                'Reply with only the exact tag text you can see. If a character is genuinely unreadable, reply UNSURE.'}]}]}
    req = urllib.request.Request('https://api.anthropic.com/v1/messages', data=json.dumps(body).encode(),
                                 headers={'x-api-key': key, 'anthropic-version': '2023-06-01',
                                          'content-type': 'application/json'})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)['content'][0]['text'].strip().upper()

n_fixed = 0
for t in tags:
    if t['status'] == 'ok':
        continue
    x0, y0, x1, y1 = t['box']
    crop = cv2.resize(img[max(0, y0 - 6):y1 + 6, max(0, x0 - 6):x1 + 6], None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    cands = [t['text']] + t.get('alts', [])
    try:
        ans = ask(cv2.imencode('.png', crop)[1].tobytes(), cands)
    except Exception as e:
        print('API error:', e); break
    t['vision'] = ans
    if FMT.valid(ans) and ans in cands:
        t['text'], t['status'] = ans, 'ok'; n_fixed += 1
    elif FMT.valid(ans):
        t['alts'] = [ans] + [c for c in t.get('alts', []) if c != ans]
json.dump(tags, open(os.path.join(a.wd, 'tags.json'), 'w'), indent=1)
print(f'vision review: {n_fixed} tags confirmed')

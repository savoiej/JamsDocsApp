"""SITREP scan-to-CAD worker.

Polls Supabase for queued drawing conversions (public.conversions), runs converter/convert.py on
each, uploads the outputs to the private "assets" bucket and writes the result back to the row.

Environment:
  SUPABASE_URL                 https://<project>.supabase.co
  SUPABASE_SERVICE_ROLE_KEY    service-role key (bypasses row-level security; keep it secret)
  WORKER_NAME                  optional label shown on claimed jobs (default: hostname)
  POLL_SECONDS                 optional, default 5
  ANTHROPIC_API_KEY            optional: second read of flagged tags by Claude

Run:  python3 worker.py            (loops forever)
      python3 worker.py --once     (one job, then exit; for testing)
"""
import os, sys, json, time, uuid, socket, shutil, tempfile, zipfile, subprocess, traceback, urllib.request, urllib.error
from datetime import datetime, timezone

URL = os.environ.get('SUPABASE_URL', '').rstrip('/')
KEY = os.environ.get('SUPABASE_SERVICE_ROLE_KEY', '')
NAME = os.environ.get('WORKER_NAME') or socket.gethostname()
POLL = float(os.environ.get('POLL_SECONDS', '5'))
HERE = os.path.dirname(os.path.abspath(__file__))
CONVERTER = os.path.join(HERE, 'converter', 'convert.py')
PLAN_MAX_W = 4800          # plan image width sent to the browser (full sheets are 14400 px)


def log(*a):
    print(datetime.now().strftime('%H:%M:%S'), *a, flush=True)


# ---------------- Supabase REST (stdlib only) ----------------
def api(method, path, body=None, headers=None, raw=False, timeout=120):
    h = {'apikey': KEY, 'Authorization': f'Bearer {KEY}'}
    data = None
    if body is not None:
        if isinstance(body, (bytes, bytearray)):
            data = bytes(body)
        else:
            data = json.dumps(body).encode(); h['Content-Type'] = 'application/json'
    h.update(headers or {})
    req = urllib.request.Request(URL + path, data=data, method=method, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = r.read()
    if raw:
        return out
    return json.loads(out) if out else None


def claim():
    rows = api('POST', '/rest/v1/rpc/claim_conversion', {'worker_name': NAME})
    return rows[0] if rows else None


def update(job_id, **fields):
    api('PATCH', f'/rest/v1/conversions?id=eq.{job_id}', fields, headers={'Prefer': 'return=minimal'})


def status_of(job_id):
    rows = api('GET', f'/rest/v1/conversions?id=eq.{job_id}&select=status')
    return rows[0]['status'] if rows else 'missing'


def download_asset(asset_id, dest):
    with open(dest, 'wb') as f:
        f.write(api('GET', f'/storage/v1/object/assets/{asset_id}', raw=True, timeout=300))


def upload_asset(path, content_type):
    ext = os.path.splitext(path)[1].lstrip('.').lower() or 'bin'
    asset_id = f'{uuid.uuid4().hex}.{ext}'
    with open(path, 'rb') as f:
        api('POST', f'/storage/v1/object/assets/{asset_id}', f.read(),
            headers={'Content-Type': content_type, 'x-upsert': 'false'}, timeout=300)
    return asset_id


# ---------------- one job ----------------
STEP_TEXT = [('clean:', 'Making the clean plan'), ('clean_dxf', 'Writing the clean DXF'),
             ('clean_vectorize', 'Tracing the clean plan'), ('rendered', 'Reading the drawing'), ('OCR done', 'Reading text'), ('tags:', 'Reading device tags'),
             ('tag_context', 'Checking tags against each other'), ('vision_review', 'Second read of unclear tags'),
             ('vectorize', 'Tracing linework'), ('symbols', 'Finding symbols'), ('scale:', 'Setting the scale'),
             ('vector_pdf', 'Copying CAD linework'), ('write_dxf', 'Writing the DXF')]


class Cancelled(Exception):
    pass


def run_converter(job, pdf, out, jobfile):
    cmd = [sys.executable, '-I', CONVERTER, pdf, out, '--page', str(job.get('page') or 0)]
    if jobfile:
        cmd += ['--job', jobfile]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail = []
    for line in p.stdout:
        line = line.rstrip(); tail = (tail + [line])[-30:]
        log('  |', line)
        for key, text in STEP_TEXT:
            if key in line:
                try:
                    if status_of(job['id']) == 'cancelled':
                        p.kill(); raise Cancelled()
                    update(job['id'], progress=text)
                except Cancelled:
                    raise
                except Exception:
                    pass
                break
    if p.wait() != 0:
        raise RuntimeError('converter failed: ' + ' / '.join(tail[-4:])[:900])


def plan_image(out, work, pdf, page, which='upright', name='plan.png'):
    """A plan picture for SITREP's floor plan: the scan (or the rendered vector page), at most 4800 px wide."""
    import cv2
    sys.path.insert(0, os.path.join(HERE, 'converter'))
    from pageimg import load as load_page
    src = os.path.join(work, which + '.png')
    if os.path.exists(src):
        im = load_page(src)          # memory-mapped; only what the resize reads is loaded
    else:
        import pymupdf
        pg = pymupdf.open(pdf)[page]
        dpi = min(300, PLAN_MAX_W / (pg.rect.width / 72))
        pix = pg.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
        fn = os.path.join(out, '_page.png'); pix.save(fn)
        im = cv2.imread(fn, cv2.IMREAD_GRAYSCALE)
    full_w, full_h = im.shape[1], im.shape[0]
    k = min(1.0, PLAN_MAX_W / full_w)
    if k < 1:
        im = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    fn = os.path.join(out, name)
    cv2.imwrite(fn, im, [cv2.IMWRITE_PNG_COMPRESSION, 9])
    return fn, full_w, full_h


def process(job):
    jid = job['id']
    tmp = tempfile.mkdtemp(prefix='conv_')
    try:
        pdf = os.path.join(tmp, 'input.pdf')
        update(jid, progress='Downloading the PDF')
        download_asset(job['input_asset'], pdf)
        settings = job.get('settings') or {}
        jobfile = None
        if settings:
            jobfile = os.path.join(tmp, 'job.json')
            json.dump({k: v for k, v in settings.items() if k in ('scale', 'tag_formats', 'clean')}, open(jobfile, 'w'))
        out = os.path.join(tmp, 'out')
        run_converter(job, pdf, out, jobfile)

        report = json.load(open(os.path.join(out, 'report.json')))
        work = os.path.join(out, '_work')
        base = os.path.splitext(os.path.basename(pdf))[0]
        stem = os.path.splitext(job['file_name'])[0][:60] or 'drawing'

        update(jid, progress='Saving the results')
        plan_fn, W, H = plan_image(out, work, pdf, job.get('page') or 0)
        assets = {'plan': upload_asset(plan_fn, 'image/png')}

        # DXF bundle: the DXF, the scan it references, the lists and the report
        zpath = os.path.join(tmp, f'{stem}_cad.zip')
        with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as z:
            for fn in os.listdir(out):
                full = os.path.join(out, fn)
                if os.path.isfile(full) and not fn.startswith('_') and fn not in ('plan.png', 'plan_clean.png') \
                        and not fn.startswith(base + '_clean'):
                    z.write(full, fn.replace(base, stem))
        assets['dxf_zip'] = upload_asset(zpath, 'application/zip')
        # clean floor plan: its own picture for SITREP and its own DXF bundle
        if os.path.exists(os.path.join(work, 'clean.png')):
            cfn, _, _ = plan_image(out, work, pdf, job.get('page') or 0, which='clean', name='plan_clean.png')
            assets['clean_plan'] = upload_asset(cfn, 'image/png')
            czip = os.path.join(tmp, f'{stem}_clean_cad.zip')
            with zipfile.ZipFile(czip, 'w', zipfile.ZIP_DEFLATED) as z:
                for suf in ('_clean.dxf', '_clean.png'):
                    f = os.path.join(out, base + suf)
                    if os.path.exists(f):
                        z.write(f, stem + suf)
            assets['clean_dxf_zip'] = upload_asset(czip, 'application/zip')
        for kind, suffix in (('tags_csv', '_device_tags.csv'), ('devices_csv', '_devices.csv')):
            fn = os.path.join(out, base + suffix)
            if os.path.exists(fn):
                assets[kind] = upload_asset(fn, 'text/csv')

        # scale -> real width of the sheet, so SITREP can put the plan on at true scale
        R = (report.get('scale') or {}).get('real_in_per_paper_in') or report.get('scale_real_in_per_paper_in')
        scale_src = (report.get('scale') or {}).get('source') or report.get('scale_source') or ''
        scale_ok = bool(R) and 'NOT FOUND' not in scale_src and 'none found' not in scale_src
        paper_w_in = (report.get('sheet_in') or [W / 300, H / 300])[0]
        sheet = dict(w_px=W, h_px=H, paper_w_in=paper_w_in,
                     real_w_mm=round(paper_w_in * R * 25.4, 1) if scale_ok else None,
                     scale_real_per_paper=R if scale_ok else None, scale_source=scale_src)

        # device tags with their place on the sheet (fractions of width/height) and a crop for unclear ones
        tags = []
        tp = os.path.join(work, 'tags.json')
        if os.path.exists(tp):
            import cv2
            sys.path.insert(0, os.path.join(HERE, 'converter'))
            from pageimg import load as load_page
            up = load_page(os.path.join(work, 'upright.png'))
            for t in json.load(open(tp)):
                x0, y0, x1, y1 = t['box']
                item = dict(tag=t['text'] if t['status'] != 'unread' else '', status=t['status'], conf=t.get('conf'),
                            alts=t.get('alts', [])[:3], u=round((x0 + x1) / 2 / W, 5), v=round((y0 + y1) / 2 / H, 5))
                if t['status'] != 'ok':
                    c = up[max(0, y0 - 8):y1 + 8, max(0, x0 - 8):x1 + 8]
                    c = cv2.resize(c, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
                    cf = os.path.join(tmp, f'crop_{len(tags)}.png'); cv2.imwrite(cf, c)
                    try:
                        item['crop'] = upload_asset(cf, 'image/png')
                    except Exception:
                        pass
                tags.append(item)
        symbols = []
        sp = os.path.join(work, 'symbols.json')
        if os.path.exists(sp):
            for s in json.load(open(sp)):
                symbols.append(dict(kind=s['name'], type=s.get('type'), note=s.get('note'), tag=s.get('tag'),
                                    u=round(s['x'] / W, 5), v=round(s['y'] / H, 5)))

        result = dict(kind=report.get('kind'), sheet=sheet, assets=assets, tags=tags, symbols=symbols,
                      counts=dict(tags=report.get('tags'), symbols=report.get('symbols'), clean=report.get('clean')),
                      seconds=report.get('seconds'))
        update(jid, status='done', progress='Done', result=result,
               finished_at=datetime.now(timezone.utc).isoformat())
        log('done', jid, f"{len(tags)} tags", f"scale={sheet['real_w_mm']}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    if not URL or not KEY:
        sys.exit('Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY.')
    once = '--once' in sys.argv
    log(f'worker {NAME} polling {URL} every {POLL}s')
    while True:
        try:
            job = claim()
        except Exception as e:
            log('claim failed:', e); time.sleep(max(POLL, 15)); continue
        if not job:
            if once:
                return
            time.sleep(POLL); continue
        log('job', job['id'], job['file_name'])
        try:
            process(job)
        except Cancelled:
            log('cancelled', job['id'])
        except Exception as e:
            traceback.print_exc()
            msg = str(e)
            if isinstance(e, urllib.error.HTTPError):
                msg = f'HTTP {e.code}: {e.read()[:300]!r}'
            try:
                update(job['id'], status='error', progress='Failed', error=msg[:1000],
                       finished_at=datetime.now(timezone.utc).isoformat())
            except Exception:
                pass
        if once:
            return


if __name__ == '__main__':
    main()

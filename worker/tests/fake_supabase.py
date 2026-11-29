"""A stand-in for the bits of Supabase the worker uses, for testing without a real project.
Usage: fake_supabase.py <port> <pdf> [settings_json]
Seeds one queued conversion whose input is <pdf>; prints the finished row as JSON when the
worker marks it done or error, then exits.
"""
import sys, json, re, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port, pdf = int(sys.argv[1]), sys.argv[2]
settings = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
KEY = 'test-service-key'
STORE = {'input.pdf': open(pdf, 'rb').read()}
ROW = dict(id='11111111-2222-3333-4444-555555555555', file_name='E-test.pdf', input_asset='input.pdf', page=0,
           settings=settings, status='queued', attempts=0, progress=None, result=None, error=None)
DONE = threading.Event()
LOG = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _auth(self):
        ok = self.headers.get('apikey') == KEY and self.headers.get('Authorization') == f'Bearer {KEY}'
        if not ok:
            self.send_response(401); self.end_headers()
        return ok

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        return self.rfile.read(n) if n else b''

    def do_POST(self):
        if not self._auth(): return
        p = urllib.parse.urlparse(self.path).path
        if p == '/rest/v1/rpc/claim_conversion':
            self._body()
            if ROW['status'] == 'queued':
                ROW.update(status='running', attempts=ROW['attempts'] + 1, progress='Starting')
                return self._json([ROW])
            return self._json([])
        m = re.fullmatch(r'/storage/v1/object/assets/([A-Za-z0-9._-]+)', p)
        if m:
            STORE[m.group(1)] = self._body(); LOG.append(('upload', m.group(1), self.headers.get('Content-Type')))
            return self._json({'Key': 'assets/' + m.group(1)})
        self._json({'message': 'not found'}, 404)

    def do_GET(self):
        if not self._auth(): return
        u = urllib.parse.urlparse(self.path)
        m = re.fullmatch(r'/storage/v1/object/assets/([A-Za-z0-9._-]+)', u.path)
        if m:
            b = STORE.get(m.group(1))
            if b is None: return self._json({'message': 'not found'}, 404)
            self.send_response(200); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b); return
        if u.path == '/rest/v1/conversions':
            return self._json([{'status': ROW['status']}])
        self._json({'message': 'not found'}, 404)

    def do_PATCH(self):
        if not self._auth(): return
        fields = json.loads(self._body() or b'{}')
        ROW.update(fields); LOG.append(('patch', sorted(fields)))
        if fields.get('progress'): print('progress:', fields['progress'], flush=True)
        self.send_response(204); self.end_headers()
        if ROW['status'] in ('done', 'error'):
            DONE.set()


srv = ThreadingHTTPServer(('127.0.0.1', port), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
print('fake supabase ready', flush=True)
DONE.wait()
json.dump(dict(row=ROW, uploads=[l for l in LOG if l[0] == 'upload'], store_sizes={k: len(v) for k, v in STORE.items()}),
          open('fake_result.json', 'w'), indent=1)
print('job finished:', ROW['status'], flush=True)
srv.shutdown()

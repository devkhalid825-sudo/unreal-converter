"""Loopback-only dashboard for publishing a packaged Unreal Wasm ZIP."""
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import threading
import urllib.request
from urllib.parse import quote
import zipfile
import unrealweb as ue

LIMIT = 8 * 1024**3
LOCK = threading.Lock()


def extract(source, dest):
    with zipfile.ZipFile(source) as z:
        entries = z.infolist()
        if len(entries) > 20000 or sum(e.file_size for e in entries) > LIMIT:
            raise ValueError('Archive exceeds 8 GiB or 20,000 entries.')
        for e in entries:
            name = e.filename
            parts = PurePosixPath(name).parts
            if (not parts or name.startswith('/') or '\\' in name or ':' in name
                    or stat.S_ISLNK(e.external_attr >> 16)
                    or any(p in ('.','..') or p.endswith((' ','.')) or
                           re.fullmatch(r'(?i)(con|nul|aux|prn|com\d|lpt\d)(\..*)?',p)
                           for p in parts)):
                raise ValueError('Invalid archive path')
            if e.is_dir():
                continue
            target = dest.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(e) as src, target.open('xb') as out:
                shutil.copyfileobj(src,out)
    roots = [p.parent for p in dest.rglob('index.html')]
    if len(roots) != 1 or len(roots[0].relative_to(dest).parts) > 1:
        raise ValueError('ZIP the Wasm folder with one index.html. Windows EXE builds need re-packaging from source.')
    root = roots[0]
    ue.inspect_web(root)
    return root


def config():
    bucket = os.getenv('UEWEB_BUCKET','')
    host = os.getenv('UEWEB_DOMAIN','')
    if not re.fullmatch('[a-z0-9][a-z0-9.-]{2,62}',bucket) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.-]+\.[a-zA-Z]{2,}',host) or not shutil.which('aws'):
        raise ValueError('Configure AWS CLI, UEWEB_BUCKET and UEWEB_DOMAIN first.')
    return bucket,host


def publish(root, key):
    bucket,host = config()
    files = ue.inspect_web(root)
    for f in sorted(files,key=lambda p:p.name=='index.html'):
        rel = f.relative_to(root).as_posix()
        mime = ue.TYPES.get(f.suffix) or ue.mimetypes.guess_type(f.name)[0] or 'application/octet-stream'
        subprocess.run(['aws','s3','cp',str(f),f's3://{bucket}/{key}/{rel}',
                        '--content-type',mime,'--cache-control','no-cache','--only-show-errors'],
                       check=True,timeout=1800)
    url = f'https://{host}/{key}/index.html'
    with urllib.request.urlopen(url,timeout=20) as response:
        if response.status != 200 or any(response.headers.get(k)!=v for k,v in ue.HEADERS.items() if k.startswith('Cross-')):
            raise ValueError('Uploaded but isolation headers failed. Check CloudFront: '+url)
    for file in files:
        if file.suffix in ('.wasm', '.pak', '.ucas', '.utoc') and file.stat().st_size:
            verify_asset(url.rsplit('/', 1)[0] + '/' + quote(file.relative_to(root).as_posix()), file)
    return url


def verify_asset(url, file):
    """Probe a single byte without downloading a large application bundle."""
    request = urllib.request.Request(url, headers={'Range': 'bytes=0-0', 'Accept-Encoding': 'identity'})
    with urllib.request.urlopen(request, timeout=20) as response, file.open('rb') as local:
        headers = response.headers
        if (response.status != 206
                or headers.get('Content-Range') != f'bytes 0-0/{file.stat().st_size}'
                or headers.get('Content-Encoding', 'identity') != 'identity'
                or headers.get('Content-Type', '').split(';')[0].strip() != ue.TYPES[file.suffix]
                or response.read(2) != local.read(1)):
            raise ValueError('Uploaded but file type or raw byte-range check failed: ' + url)


class Panel(ue.http.server.BaseHTTPRequestHandler):
    def send(self,code,data,mime='application/json'):
        self.send_response(code)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != '/' or self.headers.get('Host') != self.server.authority:
            return self.send_error(404)
        self.send(200,Path(__file__).with_name('panel.html').read_bytes(),'text/html; charset=utf-8')

    def do_POST(self):
        if (self.headers.get('Host') != self.server.authority or
            self.headers.get('Origin') != 'http://'+self.server.authority or
            self.headers.get('X-Upload') != 'zip' or self.path not in ('/local','/aws')):
            return self.send_error(403)
        if not LOCK.acquire(False):
            return self.send(409,b'{"error":"A publish is already running."}')
        try:
            if self.path == '/aws':
                config()
            size = int(self.headers.get('Content-Length','0'))
            if not 0 < size <= LIMIT:
                raise ValueError('ZIP must be between 1 byte and 8 GiB.')
            key = secrets.token_hex(12)
            with tempfile.TemporaryDirectory() as tmp:
                archive = Path(tmp)/'upload.zip'
                with archive.open('wb') as out:
                    while size:
                        part = self.rfile.read(min(size,1024**2))
                        if not part:
                            raise ValueError('Incomplete upload')
                        out.write(part)
                        size -= len(part)
                root = extract(archive, Path(tmp)/'stage')
                if self.path == '/aws':
                    url = publish(root,key)
                else:
                    dist = self.server.output/key
                    ue.package(root,dist)
                    preview = ue.server(dist,0)
                    preview.files = {key+'/'+p:f for p,f in preview.files.items()}
                    threading.Thread(target=preview.serve_forever,daemon=True).start()
                    url = f'http://127.0.0.1:{preview.server_port}/{key}/index.html'
                self.send(200,json.dumps(dict(url=url,id=key)).encode())
        except Exception as exc:
            self.send(400,json.dumps(dict(error=str(exc))).encode())
        finally:
            LOCK.release()


if __name__ == '__main__':
    with ue.http.server.ThreadingHTTPServer(('127.0.0.1',8765),Panel) as app:
        app.output = Path('releases').resolve()
        app.authority = '127.0.0.1:8765'
        print('Open http://'+app.authority+'/',flush=True)
        app.serve_forever()


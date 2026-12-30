"""Local UE 5.9 WebAssembly build and static delivery CLI."""
import argparse
import http.server

import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit
import zipfile

WINDOWS = os.name == 'nt'
HEADERS = {
    'Cross-Origin-Opener-Policy': 'same-origin',
    'Cross-Origin-Embedder-Policy': 'require-corp',
    'Cross-Origin-Resource-Policy': 'same-origin',
    'Cache-Control': 'no-cache',
}
TYPES = {'.wasm':'application/wasm', '.js':'text/javascript',
         '.json':'application/json', '.pak':'application/octet-stream',
         '.ucas':'application/octet-stream', '.utoc':'application/octet-stream'}


def inspect_web(root):
    root = Path(root).resolve()
    if not (root / 'index.html').is_file():
        raise ValueError('Select the web build folder containing index.html, not a Windows package.')
    files = []
    for path in sorted(root.rglob('*')):
        if path.is_symlink() or path.is_junction() or not path.resolve().is_relative_to(root):
            raise ValueError(f'Linked path rejected: {path}')
        if path.name.lower() in ('wasm-debug', '.git', 'node_modules', 'source', 'saved') or path.name.startswith('.env') or path.suffix.lower() in ('.exe','.dll','.symbols','.pdb','.uproject','.pem','.key','.bat','.cmd','.ps1'):
            raise ValueError(f'Unexpected private or non-web content: {path}')
        if path.is_file():
            files.append(path)
    wasm = [f for f in files if f.suffix == '.wasm']
    if not wasm:
        raise ValueError('Missing uncompressed .wasm module')
    for f in wasm:
        with f.open('rb') as stream:
            if stream.read(8) != bytes.fromhex('0061736d01000000'):
                raise ValueError(f'Invalid WebAssembly header: {f}')
    return files


def package(root, output):
    root, output = Path(root).resolve(), Path(output).resolve()
    files = inspect_web(root)
    archive = output.with_name(output.name + '.zip')
    if output.is_relative_to(root) or archive.is_relative_to(root):
        raise ValueError('Keep output outside the input folder')
    if output.exists() or archive.exists():
        raise ValueError('Output already exists. Use a fresh --out directory.')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        folder = Path(staging) / 'web'
        bundle = Path(staging) / 'web.zip'
        with zipfile.ZipFile(bundle,'w',zipfile.ZIP_STORED) as z:
            for f in files:
                rel = f.relative_to(root)
                target = folder / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f,target)
                z.write(target,rel.as_posix())
        folder.rename(output)
        bundle.rename(archive)
    print(f'{len(files)} files, {sum(f.stat().st_size for f in files):,} bytes')
    print(output, archive, sep='\n')


def build(project, engine, output, dry):
    project = Path(project).resolve()
    if project.suffix.lower() != '.uproject' or not project.is_file():
        raise ValueError('Provide an original .uproject. Windows EXE/PAK conversion is unsupported.')
    if not engine:
        raise ValueError('Set UE_ROOT or pass --engine pointing to the Unreal installation.')
    base = Path(engine).resolve() / 'Engine'
    uat = base / 'Build/BatchFiles/RunUAT.bat'
    if not dry:
        if not WINDOWS or not uat.is_file():
            raise ValueError(f'Windows RunUAT missing: {uat}')
        if not (base / 'Platforms/Wasm').is_dir():
            raise ValueError('Wasm platform missing. Install UE with web support.')
    with tempfile.TemporaryDirectory(prefix='ueweb-') as tmp:
        args = [str(uat),'BuildCookRun',f'-project={project}','-platform=Wasm',
                '-clientconfig=Shipping','-build','-cook','-stage','-pak','-iostore',
                '-package','-archive',f'-archivedirectory={tmp}','-unattended']
        if any(re.search(r'[&|<>^%!"]', a) for a in args):
            raise ValueError('Use paths without command shell metacharacters.')
        print(subprocess.list2cmdline(args),flush=True)
        if dry:
            return
        subprocess.run(args,check=True)
        package(Path(tmp)/'Wasm',output)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.do_GET(head=True)

    def do_GET(self, head=False):
        rel = unquote(urlsplit(self.path).path).lstrip('/') or 'index.html'
        path = self.server.files.get(rel)
        if not path or path.is_symlink() or not path.resolve().is_relative_to(self.server.root):
            return self.send_error(404)
        size = path.stat().st_size
        start,end = 0,size-1
        value = self.headers.get('Range')
        if value:
            match = re.fullmatch(r'bytes=([0-9]{0,18})-([0-9]{0,18})',value)
            if match and any(match.groups()):
                a,b = match.groups()
                start = int(a) if a else max(0,size-int(b))
                end = min(end,int(b)) if a and b else end
            else:
                start = size
            if start > end:
                self.send_response(416)
                self.send_header('Content-Range',f'bytes */{size}')
                self.end_headers()
                return
        self.send_response(206 if value else 200)
        if value:
            self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        for key,val in HEADERS.items():
            self.send_header(key,val)
        self.send_header('Accept-Ranges','bytes')
        self.send_header('Content-Type',TYPES.get(path.suffix) or mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
        remaining = end-start+1
        self.send_header('Content-Length',str(remaining))
        self.end_headers()
        if not head:
            with path.open('rb') as f:
                f.seek(start)
                while remaining:
                    chunk = f.read(min(remaining,65536))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)


def server(root,port):
    root = Path(root).resolve()
    files = {f.relative_to(root).as_posix():f for f in inspect_web(root)}
    httpd = http.server.ThreadingHTTPServer(('127.0.0.1',port), Handler)
    httpd.root, httpd.files = root, files
    return httpd


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='action',required=True)
    for name in ('build','package','preview','check'):
        cmd = sub.add_parser(name)
        cmd.add_argument('source',type=Path)
        if name in ('build','package'):
            cmd.add_argument('--out',type=Path,default=Path('dist'))
        if name == 'build':
            cmd.add_argument('--engine',default=os.getenv('UE_ROOT'))
            cmd.add_argument('--dry-run',action='store_true')
        if name == 'preview':
            cmd.add_argument('--port',type=int,default=8800)
    a = p.parse_args()
    if a.action == 'build':
        build(a.source,a.engine,a.out,a.dry_run)
    elif a.action == 'package':
        package(a.source,a.out)
    elif a.action == 'check':
        print(f'{len(inspect_web(a.source))} files passed structural checks only')
    else:
        with server(a.source,a.port) as s:
            print(f'http://127.0.0.1:{s.server_port}/',flush=True)
            s.serve_forever()


if __name__ == '__main__':
    try:
        main()
    except (ValueError,OSError,subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        pass


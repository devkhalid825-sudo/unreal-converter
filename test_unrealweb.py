import tempfile
import threading
import unittest
import urllib.request as web
from urllib.error import HTTPError
from unittest.mock import patch
import unrealweb as u


def fixture(root):
    root.mkdir()
    (root/'index.html').write_text("""<body>Loading<script type=module>
const {instance}=await WebAssembly.instantiateStreaming(fetch('app.wasm'));
document.body.textContent=instance.exports.answer()+' '+crossOriginIsolated;
</script>""")
    (root/'app.wasm').write_bytes(bytes.fromhex('0061736d01000000 0105016000017f 03020100 070a0106616e737765720000 0a06010400412a0b'))
    (root/'sample.pak').write_bytes(b'0123456789')


class Pipeline(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=u.Path(tmp.name)
        self.src=self.base/'Wasm'
        fixture(self.src)
        self.out=self.base/'dist'

    def test_zip(self):
        u.package(self.src,self.out)
        with u.zipfile.ZipFile(self.base/'dist.zip') as z:
            self.assertEqual(z.read('app.wasm'),(self.src/'app.wasm').read_bytes())
            self.assertIn('index.html',z.namelist())
        with self.assertRaises(ValueError):
            u.package(self.src,self.out)

    def test_invalid(self):
        (self.src/'app.wasm').write_bytes(b'wrong')
        with self.assertRaises(ValueError):
            u.inspect_web(self.src)

    def test_private(self):
        (self.src/'Wasm-Debug').mkdir()
        with self.assertRaises(ValueError):
            u.package(self.src,self.out)

    def test_input(self):
        with self.assertRaises(ValueError):
            u.build('Game.exe',self.base,self.out,True)
        with self.assertRaises(ValueError):
            u.package(self.src,self.src/'dist')

    def test_mock_uat(self):
        project=self.base/'Sample Project.uproject'
        project.write_text('{}')
        tool=self.base/'Engine/Build/BatchFiles/RunUAT.bat'
        tool.parent.mkdir(parents=True)
        tool.touch()
        (self.base/'Engine/Platforms/Wasm').mkdir(parents=True)
        def fake(args,check):
            self.assertIn('-platform=Wasm',args)
            self.assertIn('-project='+str(project),args)
            fixture(u.Path(args[-2].split('=',1)[1])/'Wasm')
        with patch.object(u.subprocess,'run',fake),patch.object(u,'WINDOWS',True):
            u.build(project,self.base,self.out,False)
        self.assertTrue((self.out/'index.html').exists())

    def test_http(self):
        with u.server(self.src,0) as s:
            threading.Thread(target=s.serve_forever,daemon=True).start()
            try:
                url=f'http://127.0.0.1:{s.server_port}/'
                with web.urlopen(url+'app.wasm') as r:
                    self.assertEqual(r.headers['Content-Type'],'application/wasm')
                    for k,v in u.HEADERS.items():
                        self.assertEqual(r.headers[k],v)
                for span,data in [('2-4',b'234'),('-2',b'89'),('8-',b'89')]:
                    with web.urlopen(web.Request(url+'sample.pak',headers={'Range':'bytes='+span})) as r:
                        self.assertEqual((r.status,r.read()),(206,data))
                for req,status in [(web.Request(url+'sample.pak',headers={'Range':'bytes=12-'}),416),(url+'%2e%2e/index.html',404)]:
                    with self.assertRaises(HTTPError) as e:
                        web.urlopen(req)
                    self.assertEqual(e.exception.code,status)
            finally:
                s.shutdown()

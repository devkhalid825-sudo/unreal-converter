import tempfile
import unittest
from unittest.mock import patch, MagicMock
from pathlib import Path
import zipfile
from test_unrealweb import fixture
import publisher as pub


class PublishTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.src = self.base/'Wasm'
        fixture(self.src)

    def test_nested(self):
        z = self.base/'test.zip'
        with zipfile.ZipFile(z,'w') as pack:
            for f in self.src.iterdir():
                pack.write(f,'Wasm/'+f.name)
        self.assertEqual(pub.extract(z,self.base/'out'),self.base/'out/Wasm')

    def test_escape(self):
        z = self.base/'bad.zip'
        with zipfile.ZipFile(z,'w') as pack:
            pack.writestr('../outside','blocked')
        with self.assertRaises(ValueError):
            pub.extract(z,self.base/'out')
        self.assertFalse((self.base/'outside').exists())

    def test_publish(self):
        reply = MagicMock()
        reply.__enter__.return_value.status = 200
        reply.__enter__.return_value.headers = pub.ue.HEADERS
        with patch.object(pub,'config',return_value=('test','demo.example.org')), patch.object(pub.subprocess,'run') as run, patch.object(pub.urllib.request,'urlopen',return_value=reply):
            url = pub.publish(self.src,'random')
            self.assertEqual(url,'https://demo.example.org/random/index.html')
            self.assertEqual(run.call_count,3)
            self.assertIn('s3://test/random/index.html',run.call_args.args[0])
            reply.__enter__.return_value.headers = {}
            with self.assertRaises(ValueError):
                pub.publish(self.src,'random')

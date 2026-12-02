"""Local family register, manuscript selection, and text review regression tests."""
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

import dashboard_config as cfg
from dashboard_database import initialize_database
from dashboard_server import PatentHandler, ThreadingHTTPServer


def word(text):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w') as z:
        z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'+escape(text)+'</w:t></w:r></w:p></w:body></w:document>')
    return buf.getvalue()


class FamilyBoardTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        paths=patch.multiple(cfg,DATA_DIR=Path(tmp.name),DB_PATH=Path(tmp.name)/'test.db')
        paths.start()
        self.addCleanup(paths.stop)
        initialize_database()
        self.server=ThreadingHTTPServer(('127.0.0.1',0),PatentHandler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def req(self,route,body=None,**params):
        if isinstance(body,dict):
            body=json.dumps(body).encode()
        url=f'http://127.0.0.1:{self.server.server_port}'+route+'?'+urllib.parse.urlencode(params)
        with urllib.request.urlopen(url,data=body) as r:
            return json.load(r) if 'json' in r.headers['Content-Type'] else r.read()

    def test_cross_member_comparison_and_pdf_preview(self):
        family='/api/family'
        self.req(family,dict(number='25',name='示例',filed='',inventors='',tags='磁芯'),action='profile')
        def member(number):
            return self.req(family,{'familyNumber':'25','applicationNumber':number,'title':'部件'},action='member')['id']
        first,last=member('CN1'),member('CN2')
        before='前案/旧.docx'
        after='一年期定稿/定稿.docx'
        for i,path,data in [(first,before,word('包含磁芯。')),(last,after,word('包含线圈。'))]:
            role,name=path.split('/')
            self.req('/api/files',data,action='upload',id=i,path=role,name=name)
        self.req(family,dict(main=after,prior=['ledger',first,before]),action='select',id=last)
        diff=self.req(family,action='compare',id=last)['changes'][0]['parts']
        self.assertIn(['del','磁芯'],diff)
        self.assertIn(['ins','线圈'],diff)
        self.assertEqual(self.req(family)['families'][0]['tags'],'磁芯')
        self.req('/api/files',b'%PDF-1.7',id=last,action='upload',path='授权版',name='grant.pdf')
        self.assertEqual(self.req('/api/files',id=last,action='preview',path='授权版/grant.pdf'),b'%PDF-1.7')
        with self.assertRaises(urllib.error.HTTPError):
            self.req('/api/reader/prepare',{},id=last)

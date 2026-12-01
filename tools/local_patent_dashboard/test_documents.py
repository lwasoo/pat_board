"""Real PDF/OCR and HTTP regression tests using generated patent fixtures."""
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pymupdf
import dashboard_config as config
import dashboard_documents as documents
from dashboard_database import connect, initialize_database, upsert_patent
from dashboard_server import PatentHandler, ThreadingHTTPServer


def sample_pdf(scanned=False):
    pdf = pymupdf.open()
    def page(lines):
        p = pdf.new_page(width=595, height=842)
        for index, text in enumerate(lines):
            p.insert_text((50, 60 + 24*index), text, fontname='china-s', fontsize=12)
        return p
    page(['CN123456789A', '(54) 发明名称', '一种测试装置', '(21) 申请号', 'CN202610000001.1',
          '(71) 申请人', '测试公司', '(72) 发明人', '张三', '(51) 分类号', 'H05K7/20', '(57) 摘要',
          '本发明提供一种测试装置，壳体和连接件相互连接，用于测试专利阅读及识别。'])
    page(['权利要求书', '1. 一种测试装置，包括壳体（1）和连接件（2），其特征在于，',
          '所述壳体（1）与连接件（2）固定连接。',
          '2. 根据权利要求1所述的测试装置，其特征在于，',
          '所述壳体（1）为金属壳体。',
          '3. 一种安装方法，包括安装上述测试装置。'])
    page(['说明书', '一种测试装置', '技术领域', '本发明涉及装置结构领域。',
          '具体实施方式', '壳体（1）和连接件（2）配合连接，形成固定结构。',
          '图1为该测试装置的结构示意图，部件编号1指壳体，编号2指连接件。'])
    p=page(['说明书附图'])
    p.draw_rect(pymupdf.Rect(150, 200, 400, 450), width=2)
    p.draw_line(pymupdf.Point(200, 250),pymupdf.Point(120, 170))
    p.draw_line(pymupdf.Point(380, 240),pymupdf.Point(450, 170))
    p.insert_text((105,160),'1',fontsize=24)
    p.insert_text((440,160),'2',fontsize=24)
    p.insert_text((260,520),'Fig. 1',fontsize=16)
    if not scanned:
        data=pdf.tobytes();pdf.close();return data
    raster=pymupdf.open()
    for p in pdf:
        pix=p.get_pixmap(matrix=pymupdf.Matrix(2,2))
        target=raster.new_page(width=p.rect.width,height=p.rect.height)
        target.insert_image(target.rect,stream=pix.tobytes('png'))
    data=raster.tobytes();raster.close();pdf.close();return data


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory()
        directory=Path(self.temporary.name)
        self.paths=patch.multiple(config,DATA_DIR=directory,DB_PATH=directory/'patents.db',
            NOTIFICATION_CONFIG_PATH=directory/'notification_config.json')
        self.paths.start();initialize_database()
        with closing(connect()) as conn, conn:
            self.id=upsert_patent(conn,{'applicationNumber':'CN-TEST','title':'原台账标题','applicationDate':'2026-01-01'})
        self.server=ThreadingHTTPServer(('127.0.0.1',0),PatentHandler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.base=f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join()
        deadline=time.monotonic()+120
        while documents._ACTIVE and time.monotonic()<deadline:time.sleep(.05)
        self.paths.stop();self.temporary.cleanup()

    def request(self,suffix='',method='GET',data=None):
        url=self.base+'/api/patents/document'+suffix+('?id='+str(self.id))
        request=urllib.request.Request(url,data=data,method=method,headers={'Content-Type':'application/pdf' if method=='POST' and not suffix else 'application/json'})
        with urllib.request.urlopen(request,timeout=10) as response:
            body=response.read()
            return json.loads(body) if response.headers['Content-Type'].startswith('application/json') else body

    def wait_completed(self):
        deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            result=self.request()
            if result['document']['analysis']['status'] not in {'queued','processing'}:
                return result['document']
            time.sleep(.1)
        self.fail('PDF extraction did not complete')

    def wait_ready(self):
        result=self.wait_completed()
        self.assertEqual(result['analysis']['status'],'ready',result)
        return result

    def files(self, method='GET', data=None, **params):
        query = urllib.parse.urlencode({'id':self.id, **params})
        req = urllib.request.Request(self.base+'/api/files?'+query, data=data, method=method)
        with urllib.request.urlopen(req, timeout=10) as response:
            body = response.read()
            return json.loads(body) if 'json' in response.headers['Content-Type'] else body

    def test_file_lab_upload_search_replacement_and_pruning(self):
        pdf = sample_pdf()
        self.request(method='POST', data=pdf)
        self.wait_ready()
        record = documents.document_record(self.id)
        root = config.DATA_DIR/'documents'/'CN123456789A'
        self.assertIn(root, documents.managed_path(record['object_path']).parents)
        self.files('POST', action='mkdir', name='审查')
        self.files('POST', path='审查', action='mkdir', name='答复')
        self.files('POST', b'notice', path='审查/答复', action='upload', name='通知书.pdf')
        self.files('POST', b'receipt', path='年费', action='upload', name='凭证.pdf')
        for name in ['../越界', '_原文', 'CON', 'a:b']:
            with self.assertRaises(urllib.error.HTTPError):
                self.files('POST', b'x', action='upload', name=name)
        with self.assertRaises(urllib.error.HTTPError):
            self.files('POST', b'overwrite', path='年费', action='upload', name='凭证.pdf')
        self.assertEqual(self.files(q='通知')['items'][0]['path'], '审查/答复/通知书.pdf')
        self.assertEqual(self.files(action='catalog', q='通知')['items'][0]['id'], self.id)
        self.request(method='POST', data=pdf)
        self.wait_ready()
        self.assertEqual(self.files(action='download', path='年费/凭证.pdf'), b'receipt')
        self.files('DELETE', path='审查/答复/通知书.pdf')
        self.assertFalse((root/'审查').exists())
        version = self.files()['items'][0]['version']
        self.files('DELETE', action='original', version=version)
        self.assertTrue((root/'年费/凭证.pdf').exists())
        self.files('DELETE', path='年费')
        self.assertFalse(root.exists())

    def test_file_lab_migrates_legacy_pdf_and_analysis(self):
        directory = config.DATA_DIR/'documents'/('a'*32)
        directory.mkdir(parents=True)
        pdf = sample_pdf()
        (directory/'original.pdf').write_bytes(pdf)
        documents.save_analysis(directory/'original.pdf', {'status':'ready','metadata':{'publicationNumber':'CN123456789A'}})
        with closing(connect()) as conn, conn:
            conn.execute("INSERT INTO patent_documents(patent_id,object_path,file_name,size) VALUES(?,?,?,?)",
                         (self.id, 'documents/'+directory.name+'/original.pdf','旧专利.pdf',len(pdf)))
        self.assertEqual(self.files()['folder'], 'CN123456789A')
        self.assertFalse(directory.exists())
        self.assertEqual(self.request('/file'), pdf)
        self.assertEqual(self.request()['document']['analysis']['metadata']['publicationNumber'], 'CN123456789A')

    def test_missing_engine_scan_fails_without_rendering_every_page(self):
        with patch.object(documents,'ocr_command',return_value=[]), patch.object(documents,'ocr_page') as ocr, patch.object(documents,'render_for_ocr') as render:
            self.request(method='POST',data=sample_pdf(scanned=True))
            result=self.wait_completed()['analysis']
            self.assertEqual(result['status'],'failed')
            self.assertEqual(result['errorCode'],'OCR_ENGINE_MISSING')
            self.assertEqual(result['ocrUnavailablePages'],[1,2,3,4])
            self.assertEqual(sum('未找到 Tesseract' in w for w in result['warnings']),1)
            self.assertIn('Tesseract',result['message'])
            ocr.assert_not_called()
            render.assert_not_called()
            self.assertTrue(self.request('/file').startswith(b'%PDF-'))

    def test_native_text_survives_missing_ocr_engine(self):
        with patch.object(documents,'ocr_command',return_value=[]), patch.object(documents,'ocr_page') as ocr:
            self.request(method='POST',data=sample_pdf())
            result=self.wait_ready()['analysis']
            self.assertEqual(len(result['claims']),3)
            self.assertTrue(result['ocrUnavailable'])
            self.assertIn('未完成',result['message'])
            ocr.assert_not_called()

    def test_text_pdf_upload_classification_linking_and_correction(self):
        self.request(method='POST',data=sample_pdf())
        document=self.wait_ready();a=document['analysis']
        self.assertEqual([p['section'] for p in a['pages']],['basic','claims','description','drawings'])
        self.assertEqual([c['kind'] for c in a['claims']],['independent','dependent','independent'])
        self.assertEqual(a['claims'][1]['dependencies'],[1])
        self.assertIn('壳体',next(r for r in a['references'] if r['number']=='1')['name'])
        reference=next(r for r in a['references'] if r['number']=='1')
        self.assertTrue(any(m['page']==4 for m in reference['matches']))
        self.assertTrue(self.request('/file').startswith(b'%PDF-'))
        self.assertTrue(self.request('/page').startswith(b'\x89PNG'))
        corrected=self.request(method='PATCH',data=json.dumps({'version':document['version'],
            'claimsText':'1. 一种装置，包括壳体（1）。\n2. 根据权利要求1所述的装置。',
            'annotation':{'page':4,'number':'1','box':[.1,.2,.03,.03]}}).encode())
        self.assertTrue(corrected['document']['analysis']['reviewed'])
        self.assertEqual(corrected['document']['analysis']['references'][0]['matches'][0]['source'], 'manual')
        with closing(connect()) as conn:
            self.assertEqual(conn.execute('SELECT title FROM patents WHERE id=?',(self.id,)).fetchone()[0],'原台账标题')
        self.assertTrue(self.request(method='DELETE')['deleted'])
        self.assertIsNone(self.request()['document'])
        self.assertFalse(list((config.DATA_DIR/'documents').glob('*/original.pdf')))

    def test_scanned_pdf_chinese_ocr(self):
        self.assertTrue(documents.capabilities()['ocr'],'Chinese and English Tesseract models are required')
        self.request(method='POST',data=sample_pdf(scanned=True))
        a=self.wait_ready()['analysis']
        self.assertTrue(all(p['ocr'] for p in a['pages']))
        self.assertEqual(len(a['claims']),3,a)
        self.assertEqual(a['claims'][1]['kind'],'dependent')
        self.assertIn('金属壳体', a['claims'][1]['text'])
        ref=next(r for r in a['references'] if r['number']=='1')
        self.assertTrue(ref['matches'],a)

    def test_reject_invalid_pdf_and_stale_corrections(self):
        for data in [b'not a pdf',b'%PDF- invalid']:
            with self.assertRaises(urllib.error.HTTPError) as caught:self.request(method='POST',data=data)
            self.assertEqual(caught.exception.code,400)
        self.assertIsNone(self.request()['document'])
        self.request(method='POST',data=sample_pdf());self.wait_ready()
        self.assertFalse(self.request()['document']['analysis']['needsReanalysis'])
        record=documents.document_record(self.id)
        path=documents.managed_path(record['object_path'])
        old=documents.read_analysis(path)
        old['parserVersion']=1
        documents.save_analysis(path,old)
        self.assertTrue(self.request()['document']['analysis']['needsReanalysis'])
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request(method='PATCH',data=json.dumps({'version':'stale','claimsText':'1. test'}).encode())
        self.assertEqual(caught.exception.code,400)
        moved = path.with_name('origin.pdf')
        path.rename(moved)
        try:
            with self.assertRaises(urllib.error.HTTPError) as missing:
                self.request('/retry', method='POST')
            self.assertEqual(missing.exception.code,404)
            message=json.loads(missing.exception.read())['error']
            self.assertIn('原始 PDF 文件不存在',message)
            self.assertIn('original.pdf',message)
        finally:
            moved.rename(path)


if __name__=='__main__':unittest.main()

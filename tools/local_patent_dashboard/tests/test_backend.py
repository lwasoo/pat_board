"""HTTP and persistence regression tests for the backend module boundaries."""
import io
import json
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import patent_dashboard.config as config
from patent_dashboard.backup import FORMAT, previous_path, recover_interrupted_restore, restore_backup
from patent_dashboard.database import connect, initialize_database
from patent_dashboard.web.server import PatentHandler


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        directory = Path(self.temporary.name)/'data'
        self.paths = patch.multiple(
            config, DATA_DIR=directory, DB_PATH=directory / 'patents.db',
        )
        self.paths.start()
        self.addCleanup(self.paths.stop)
        initialize_database()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), PatentHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, path, method='GET', payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={'Content-Type': 'application/json'},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    def test_patent_and_fee_lifecycle(self):
        self.assertTrue(self.request('/health')['ok'])
        payload = {'applicationNumber': 'CN-HTTP-TEST', 'title': '测试专利',
                   'applicationDate': '2026-01-01', 'inventors': '张三'}
        patent = self.request('/api/patents', 'POST', payload)['patent']
        patent_id = patent['id']
        payload['title'] = '修改后的专利'
        updated = self.request(f'/api/patents?id={patent_id}', 'PUT', payload)
        self.assertEqual(updated['patent']['title'], payload['title'])
        self.assertEqual(self.request('/api/patents')['patents'][0]['inventors'], '张三')
        fee = {'patentId': patent_id, 'feeType': '年费', 'feeRegion': '中国',
               'dueDate': '2027-01-01', 'amount': 100, 'status': '待缴费'}
        fee_id = self.request('/api/fees', 'POST', fee)['id']
        fee['amount'] = 200
        self.assertTrue(self.request(f'/api/fees?id={fee_id}', 'PATCH', fee)['updated'])
        self.assertEqual(self.request('/api/fees')['fees'][0]['amount'], 200)
        self.assertEqual(self.request(f'/api/patents?id={patent_id}', 'DELETE')['deleted'], 1)
        self.assertEqual(self.request('/api/patents')['patents'], [])
        self.assertEqual(self.request('/api/fees')['fees'], [])

    def test_assets_workbooks_and_retired_api(self):
        for page in ['/', '/index.html', '/reader.html', '/files.html']:
            with urllib.request.urlopen(self.base + page, timeout=5) as response:
                self.assertEqual(response.headers.get_content_type(), 'text/html')
                html = response.read().decode('utf-8')
            assets = re.findall(r'(?:src|href)="(/[^"\s]+\.(?:js|css))"', html)
            self.assertTrue(assets, page)
            for path in assets:
                with self.subTest(page=page, asset=path):
                    with urllib.request.urlopen(self.base + path, timeout=5) as response:
                        allowed_types = {'text/javascript', 'application/javascript'} if path.endswith('.js') else {'text/css'}
                        self.assertIn(response.headers.get_content_type(), allowed_types)
                        self.assertTrue(response.read())
        for path in ['/api/patents/template', '/api/patents/export']:
            with self.subTest(path=path):
                with urllib.request.urlopen(self.base + path, timeout=5) as response:
                    data = response.read()
                with zipfile.ZipFile(io.BytesIO(data)) as workbook:
                    self.assertIsNone(workbook.testzip())
                    self.assertIn('xl/workbook.xml', workbook.namelist())
        with self.assertRaises(urllib.error.HTTPError) as response:
            self.request('/api/notifications')
        self.assertEqual(response.exception.code, 404)
        with response.exception as error:
            self.assertEqual(error.headers.get_content_type(), 'application/json')

    def test_full_backup_preview_restore_and_retained_previous_data(self):
        patent = self.request('/api/patents','POST',dict(applicationNumber='CN-BACKUP',title='原专利',familyNumber='备份家族'))['patent']
        self.request('/api/fees','POST',dict(patentId=patent['id'],feeType='年费',amount=0,dueDate='2028-01-01'))
        with closing(connect()) as conn, conn:
            conn.execute("UPDATE patents SET tags='旧标签' WHERE id=?", (patent['id'],))
            conn.execute("""INSERT INTO word_label_boxes(scope,record_id,path,image_version,key,x,y,w,h)
                         VALUES('ledger',?,'前案/a.docx','version','10',0.2,0.2,0.1,0.1)""", (patent['id'],))
        documents = config.DATA_DIR/'documents'/'样例'
        (documents/'空目录').mkdir(parents=True)
        file = documents/'通知书.pdf'
        file.write_bytes(b'%PDF-1.4 archived')
        with urllib.request.urlopen(self.base+'/api/backup',timeout=5) as response:
            self.assertEqual(response.headers.get_content_type(), 'application/zip')
            data = response.read()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertNotIn('data/patents.db-wal', archive.namelist())
        self.request('/api/patents','POST',dict(applicationNumber='CN-LATEST',title='恢复前新增专利'))
        file.write_bytes(b'updated')
        request = urllib.request.Request(self.base+'/api/backup?action=preview',data=data)
        with urllib.request.urlopen(request,timeout=5) as response:
            preview = json.load(response)
        self.assertEqual({key:preview[key] for key in ('families','patents','fees','attachments')},
                         dict(families=1,patents=1,fees=1,attachments=1))
        self.assertEqual(len(self.request('/api/patents')['patents']),2)
        result = self.request('/api/backup?action=restore','POST',dict(token=preview['token']))
        self.assertEqual(len(self.request('/api/patents')['patents']),1)
        self.assertEqual(self.request('/api/patents')['patents'][0]['tags'],'旧标签')
        self.assertEqual(file.read_bytes(),b'%PDF-1.4 archived')
        self.assertTrue((documents/'空目录').is_dir())
        with closing(connect()) as conn:
            self.assertEqual(conn.execute("SELECT key FROM word_label_boxes").fetchone()[0],'10')
        previous = config.DATA_DIR.parent/result['previous']
        self.assertEqual((previous/file.relative_to(config.DATA_DIR)).read_bytes(),b'updated')
        self.assertTrue((previous/'patents.db').is_file())
        with self.assertRaises(urllib.error.HTTPError) as response:
            self.request('/api/backup?action=restore','POST',dict(token=preview['token']))
        self.assertEqual(response.exception.code,400)
        response.exception.close()

    def test_restore_rejects_mutations_from_old_browser_pages(self):
        with urllib.request.urlopen(self.base+'/',timeout=5) as response:
            html = response.read().decode()
        version = re.search(r'name="patent-data-version" content="([0-9a-f]+)"', html)[1]
        with urllib.request.urlopen(self.base+'/api/backup',timeout=5) as response:
            archive = response.read()
        old = dict(applicationNumber='CN-STALE',title='旧页面的表单')
        last = self.request('/api/patents','POST',old)['patent']
        with urllib.request.urlopen(self.base+'/api/backup?action=preview',data=archive,timeout=5) as response:
            preview = json.load(response)
        restored = self.request('/api/backup?action=restore','POST',dict(token=preview['token']))
        new = self.request('/api/patents','POST',dict(applicationNumber='CN-NEW',title='恢复后新记录'))['patent']
        self.assertEqual(last['id'],new['id'])
        url = self.base+'/api/patents?id='+str(last['id'])
        for headers in ({'Sec-Fetch-Mode':'same-origin','X-Patent-Data-Version':version}, {'Sec-Fetch-Mode':'same-origin'}):
            request = urllib.request.Request(url,data=json.dumps(old).encode(),method='PUT',headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as blocked:
                urllib.request.urlopen(request,timeout=5)
            self.assertEqual(blocked.exception.code,409)
            blocked.exception.close()
        self.assertEqual(self.request('/api/patents')['patents'][0]['applicationNumber'],'CN-NEW')
        self.assertNotEqual(version,restored['dataVersion'])
        updated = dict(applicationNumber='CN-NEW',title='刷新后编辑')
        headers = {'Sec-Fetch-Mode':'same-origin','X-Patent-Data-Version':restored['dataVersion']}
        request = urllib.request.Request(url,data=json.dumps(updated).encode(),method='PUT',headers=headers)
        with urllib.request.urlopen(request,timeout=5) as response:
            self.assertEqual(json.load(response)['patent']['title'],updated['title'])

    def test_backup_rejects_paths_outside_data_and_recovers_interrupted_swap(self):
        invalid = io.BytesIO()
        with zipfile.ZipFile(invalid,'w') as archive:
            archive.writestr('manifest.json',json.dumps(FORMAT))
            archive.writestr('data/../invalid','invalid')
        request = urllib.request.Request(self.base+'/api/backup?action=preview',data=invalid.getvalue())
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request,timeout=5)
        self.assertEqual(error.exception.code,400)
        error.exception.close()
        self.assertFalse((config.DATA_DIR.parent/'invalid').exists())
        config.DATA_DIR.rename(previous_path())
        recover_interrupted_restore()
        self.assertTrue(config.DB_PATH.exists())

    def test_restore_rolls_back_when_initialization_fails(self):
        self.request('/api/patents','POST',dict(applicationNumber='CN-KEEP',title='恢复前记录'))
        staged = config.DATA_DIR.parent/'staged'
        staged.mkdir()
        with patch('patent_dashboard.backup.initialize_database',side_effect=OSError('simulated restore failure')):
            with self.assertRaisesRegex(OSError,'simulated restore failure'):
                restore_backup(staged)
        self.assertEqual(self.request('/api/patents')['patents'][0]['applicationNumber'],'CN-KEEP')
        self.assertTrue(staged.is_dir())
        self.assertFalse(previous_path().exists())

    def test_excel_fee_conflict_can_be_chosen_through_http(self):
        from patent_dashboard.excel.workbook import build_xlsx

        number = 'CN-PREVIEW'
        self.request('/api/patents','POST',dict(applicationNumber=number,title='测试'))
        fee = dict(applicationNumber=number,feeType='年费',dueDate='2028-01-31',status='待缴费')
        def upload(book, options='', headers=None):
            request = urllib.request.Request(self.base+'/api/patents/excel'+options,data=book,headers=headers or {})
            with urllib.request.urlopen(request,timeout=5) as response:
                return json.load(response)
        upload(build_xlsx([], [dict(fee,amount=1800)]))
        book = build_xlsx([], [dict(fee,amount=2000)])
        preview = upload(book,'?preview=1')
        conflict, = preview['feeConflicts']
        decision = json.dumps({conflict['index']:conflict['existing'][0]['id']}).encode()
        result = upload(decision+book,headers={'X-Import-Preview':preview['token'],'X-Fee-Choice-Bytes':str(len(decision))})
        self.assertEqual((result['feeAdded'],result['feeUpdated']),(0,1))
        self.assertEqual([fee['amount'] for fee in self.request('/api/fees')['fees']],[2000])

    def test_database_reinitialization_preserves_data(self):
        self.request('/api/patents', 'POST', {
            'applicationNumber': 'CN-PERSIST', 'title': '持久化测试',
        })
        initialize_database()
        with closing(connect()) as connection:
            self.assertEqual(connection.execute('SELECT title FROM patents').fetchone()[0], '持久化测试')
            self.assertEqual(connection.execute('PRAGMA foreign_keys').fetchone()[0], 1)

    def test_invalid_patent_rolls_back(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request('/api/patents', 'POST', {'applicationNumber': 'INVALID'})
        self.assertEqual(error.exception.code, 400)
        self.assertEqual(self.request('/api/patents')['patents'], [])

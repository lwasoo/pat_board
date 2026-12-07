"""Managed originals and file management for existing databases."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import patent_dashboard.config as config
from patent_dashboard.database import connect, initialize_database, upsert_patent
from patent_dashboard.web.server import PatentHandler


class DocumentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        paths = patch.multiple(config, DATA_DIR=self.directory, DB_PATH=self.directory/'patents.db')
        paths.start()
        self.addCleanup(paths.stop)
        initialize_database()
        with closing(connect()) as conn, conn:
            self.id = upsert_patent(conn, {'applicationNumber':'CN-TEST','title':'原台账标题'})
        server = ThreadingHTTPServer(('127.0.0.1',0), PatentHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f'http://127.0.0.1:{server.server_port}'

    def request(self, route, method='GET', data=None, **params):
        query = urllib.parse.urlencode({'id':self.id, **params})
        req = urllib.request.Request(self.base+route+'?'+query, data=data, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                data = response.read()
                return json.loads(data) if 'json' in response.headers['Content-Type'] else data
        except urllib.error.HTTPError as error:
            error.close()
            raise

    def test_files_upload_search_and_pruning(self):
        files = '/api/files'
        self.request(files, 'POST', b'{}', path='审查', action='mkdir', name='答复')
        self.request(files, 'POST', b'%PDF-1.4 notice', path='审查/答复', action='upload', name='通知书.pdf')
        self.request(files, 'POST', b'%PDF-1.4 receipt', path='年费', action='upload', name='凭证.pdf')
        for name in ['../越界', '_原文', 'CON', 'a:b']:
            with self.assertRaises(urllib.error.HTTPError):
                self.request(files, 'POST', b'x', action='upload', name=name)
        with self.assertRaises(urllib.error.HTTPError) as conflict:
            self.request(files, 'POST', b'overwrite', path='年费', action='upload', name='凭证.pdf')
        self.assertEqual(conflict.exception.code, 409)
        self.assertEqual(self.request(files, q='通知')['items'][0]['path'], '审查/答复/通知书.pdf')
        self.assertEqual(self.request(files, action='catalog', q='通知')['items'][0]['id'], self.id)
        self.assertEqual(self.request(files, action='download', path='年费/凭证.pdf'), b'%PDF-1.4 receipt')
        self.request(files, 'DELETE', path='审查/答复/通知书.pdf')
        self.assertEqual(self.request(files, path='审查')['items'], [])
        folder = self.request(files)['folder']
        self.request(files, 'DELETE', path='年费')
        self.assertFalse((self.directory/'documents'/folder).exists())

    def test_legacy_original_is_migrated_and_previewed_without_pdf_parser(self):
        directory = self.directory/'documents'/('a'*32)
        directory.mkdir(parents=True)
        pdf = b'%PDF-1.4 local legacy file'
        analysis = json.dumps({'status':'ready','metadata':{'publicationNumber':'CN123456789A'}})
        (directory/'original.pdf').write_bytes(pdf)
        (directory/'analysis.json').write_text(analysis, encoding='utf-8')
        with closing(connect()) as conn, conn:
            conn.execute("INSERT INTO patent_documents(patent_id,object_path,file_name,size) VALUES(?,?,?,?)",
                         (self.id, f'documents/{directory.name}/original.pdf', '旧专利.pdf', len(pdf)))
        with self.assertRaises(urllib.error.HTTPError) as retired:
            self.request('/api/patents/document', 'POST', pdf)
        self.assertEqual(retired.exception.code, 410)
        listing = self.request('/api/files')
        self.assertEqual(listing['folder'], 'CN123456789A')
        self.assertFalse(directory.exists())
        original = listing['items'][0]
        self.assertEqual(self.request('/api/patents/document/file', v=original['version']), pdf)
        migrated = self.directory/'documents'/'CN123456789A'/'_原文'/original['version']
        self.assertEqual((migrated/'analysis.json').read_text(encoding='utf-8'), analysis)
        self.request('/api/files', 'DELETE', action='original', version=original['version'])
        self.assertFalse(migrated.exists())

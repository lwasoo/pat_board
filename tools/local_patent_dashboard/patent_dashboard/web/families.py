"""HTTP routes for family profiles, documents and manuscript actions."""
import hashlib
import sqlite3
import urllib.parse
import zipfile
from contextlib import ExitStack
from contextlib import closing
from xml.etree.ElementTree import ParseError

from patent_dashboard.database import connect, duplicate_applications, family_catalog as catalog, family_exists, upsert_patent
from patent_dashboard.documents.catalog import family_file_root, resolve
from patent_dashboard.documents.legacy_pdf import inspect_document
from patent_dashboard.documents.storage import FILE_LOCK
from patent_dashboard.excel.workbook import preview_xlsx
from patent_dashboard.families import family_attachments, family_inventory, save_profile
from patent_dashboard.reading.annotations import save_label_box, saved_label_boxes
from patent_dashboard.reading.drafts import compare_drafts, load_drafts, manuscript
from patent_dashboard.reading.manuscript import image_labels, word_reader


def handle_family(handler, method):
    route=handler.route()
    if route.path != '/api/family':
        return False
    q=dict(urllib.parse.parse_qsl(route.query))
    try:
        op=q.get('action','')
        scope=q.get('scope','ledger')
        if scope not in ('library','ledger'):
            raise ValueError('记录类型无效。')
        record_id=int(q.get('id',0))
        table='reading_items' if scope=='library' else 'patents'
        with ExitStack() as stack:
            if method=='POST' and op in ('select','word-label-box'):
                stack.enter_context(FILE_LOCK)
            conn=stack.enter_context(closing(connect()))
            stack.enter_context(conn)
            if method=='GET' and not op:
                data={'families':catalog(conn),'duplicateApplications':duplicate_applications(conn)}
            elif method=='POST' and op=='profile':
                data=save_profile(conn,handler.read_json())
            elif method=='POST' and op=='member':
                body=handler.read_json()
                data={'id':upsert_patent(conn,body,create_only=True)}
            elif method=='POST' and op=='move':
                family=handler.read_json()['family']
                conn.execute('BEGIN IMMEDIATE')
                if not family_exists(conn,family):
                    raise ValueError('请选择已有家族。')
                if not conn.execute(f'UPDATE {table} SET family_number=? WHERE id=?',(family,record_id)).rowcount:
                    raise FileNotFoundError('专利记录不存在。')
                data={'family':family}
            elif method=='GET' and op=='attachments':
                data={'items':family_attachments(conn,q['family'],q['section'])}
            elif method=='GET' and op=='inventory':
                data={'items':family_inventory(conn,q['family'])}
            elif method=='GET' and op=='sheet':
                if 'family' in q:
                    if not family_exists(conn,q['family']):
                        raise FileNotFoundError('专利家族不存在。')
                    root=family_file_root(q['family'],conn)
                else:
                    root,_,_=inspect_document(record_id,scope=='library')
                path=resolve(root,q['path'])
                data={'sheets':preview_xlsx(path)}
            elif method=='GET' and op=='word':
                data={'paragraphs':manuscript(record_id,scope,q['path'])}
            elif (method=='GET' and op in ('word-reader','word-image','word-labels')
                  or method=='POST' and op=='word-label-box'):
                root, _, _ = inspect_document(record_id, scope=='library')
                document, media = word_reader(resolve(root, q['path']))
                if op=='word-reader':
                    data=document
                else:
                    image_id=int(q['image'])
                    if not 0 <= image_id < len(media):
                        raise ValueError('此 Word 中没有该附图。')
                    mime, image=media[image_id]
                    if op=='word-image':
                        handler.send_response(200)
                        handler.send_header('Content-Type', mime)
                        handler.send_header('Content-Length', str(len(image)))
                        handler.send_header('Cache-Control', 'no-store')
                        handler.send_header('X-Content-Type-Options', 'nosniff')
                        handler.end_headers()
                        handler.wfile.write(image)
                        return True
                    version=hashlib.sha256(image).hexdigest()
                    image_key=(scope,record_id,q['path'],version)
                    if method=='POST':
                        origin=handler.headers.get('Origin')
                        if origin and urllib.parse.urlsplit(origin).netloc!=handler.headers.get('Host'):
                            raise ValueError('请从本机看板保存标号框。')
                        data={'label':save_label_box(conn,image_key,handler.read_json(),document)}
                    else:
                        manual=saved_label_boxes(conn,image_key)
                        data=image_labels(image, version)
                        overridden={label['key'] for label in manual}
                        data['labels']=manual+[label for label in data['labels'] if label['key'] not in overridden]
                        data['version']=version
            elif op in ('drafts','select','compare'):
                selection = None
                if op == 'select' and method == 'POST':
                    body = handler.read_json()
                    selection = body['main'], body['prior']
                elif method != 'GET' or op == 'select':
                    raise ValueError('请求方式错误。')
                drafts = load_drafts(conn, scope, record_id, selection)
                data = {'changes': compare_drafts(drafts)} if op == 'compare' else drafts
            else:
                raise ValueError('未知操作。')
        handler.json_response(data)
    except (BrokenPipeError, ConnectionResetError):
        return True
    except FileNotFoundError as exc:
        handler.json_response({'error':str(exc)},404)
    except (KeyError,ValueError,TypeError,OSError,sqlite3.Error,zipfile.BadZipFile,ParseError) as exc:
        handler.json_response({'error':str(exc)},400)
    return True

"""Local family register, manuscript selection and text comparison."""
import hashlib
import json
import sqlite3
import urllib.parse
import zipfile
from xml.etree.ElementTree import ParseError
from dashboard_excel import xlsx_matrices
from contextlib import closing

from dashboard_database import connect, family_exists, family_members, upsert_patent
from dashboard_file_lab import FAMILY_SECTIONS, family_file_root, inspect, resolve, entries
from dashboard_local_items import keyword_list
from dashboard_word import changes, paragraphs
from dashboard_word_reader import image_labels, word_reader


def catalog(conn):
    families = {}
    for member in family_members(conn):
        key = member['family']
        family = families.setdefault(key,dict(number=key,name=member['familyName'] or member['title'],
                                              filed='',inventors='',tags='',members=[]))
        family['members'].append(member)
        if not family['filed']:
            family['filed'] = member['filed']
        names = list(dict.fromkeys((family['inventors']+' '+(member['inventors'] or '')).split()))
        family['inventors'] = ' '.join(names)
    for row in conn.execute('SELECT * FROM family_profiles'):
        family = families.setdefault(row['number'],{'members':[]})
        for key in row.keys():
            family[key] = row[key] or family.get(key,'')
    return sorted(families.values(),key=lambda f:(f['filed'],f['number']),reverse=True)


def family_attachments(conn, number, section):
    if section not in FAMILY_SECTIONS:
        raise ValueError('家族资料类别无效。')
    if not family_exists(conn, number):
        raise FileNotFoundError('专利家族不存在。')
    root = family_file_root(number)
    result = [dict(file, family=number) for file in entries(root, resolve(root, section), '', recursive=True)
              if not file['folder']]
    seen = {root}
    for member in family_members(conn, number):
        try:
            folder, _, _ = inspect(member['id'], member['scope']=='library')
        except FileNotFoundError:
            continue
        if folder in seen:
            continue
        seen.add(folder)
        result.extend(dict(file, id=member['id'], scope=member['scope'], member=member['number'])
                      for file in entries(folder, resolve(folder, section), '', recursive=True)
                      if not file['folder'])
    return result


def word_files(member):
    root,_,_ = inspect(member['id'], member['scope']=='library')
    result=[]
    for role in ('前案','一年期定稿'):
        directory=resolve(root,role)
        if not directory.is_dir():
            continue
        for entry in entries(root,directory,'.doc'):
            if entry['folder'] or entry['name'].startswith('~$') or not entry['name'].lower().endswith(('.doc','.docx')):
                continue
            result.append(dict(scope=member['scope'],id=member['id'],path=entry['path'],role=role,
                               label=f"{member['number']} · {entry['path']}"))
    return result


def manuscript(record_id, scope, name):
    root,_,_ = inspect(record_id,scope=='library')
    return paragraphs(resolve(root,name))


def saved_label_boxes(conn, image_key):
    rows = conn.execute("""SELECT key,x,y,w,h FROM word_label_boxes
                           WHERE scope=? AND record_id=? AND path=? AND image_version=?""", image_key)
    return [dict(row, manual=True) for row in rows]


def save_label_box(conn, image_key, body, document):
    if body.get('version') != image_key[-1]:
        raise ValueError('当前附图已变更，请刷新后再框选。')
    key = body.get('key')
    rows = document['description']+[p for c in document['claims'] for p in c['paragraphs']]
    if not any(['part',key] == s[1:] for row in rows for s in row['segments']):
        raise ValueError('正文中没有这个标号。')
    values = [body.get(name) for name in ('x','y','w','h')]
    if any(type(value) not in (int,float) or not 0 <= value <= 1 for value in values):
        raise ValueError('标号框坐标无效。')
    x,y,w,h = values
    if w<=0 or h<=0 or x+w>1.000000001 or y+h>1.000000001:
        raise ValueError('请在附图范围内框选标号。')
    conn.execute("""INSERT INTO word_label_boxes(scope,record_id,path,image_version,key,x,y,w,h)
                    VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(scope,record_id,path,image_version,key)
                    DO UPDATE SET x=excluded.x,y=excluded.y,w=excluded.w,h=excluded.h""",
                 (*image_key,key,x,y,w,h))
    return {'key':key,'x':x,'y':y,'w':w,'h':h,'manual':True}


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
        with closing(connect()) as conn, conn:
            if method=='GET' and not op:
                data={'families':catalog(conn)}
            elif method=='POST' and op=='profile':
                body=handler.read_json()
                number=body['number'].strip()
                if not number or not body['name'].strip():
                    raise ValueError('请填写家族编号和简要名称。')
                conn.execute('INSERT INTO family_profiles VALUES(?,?,?,?,?) ON CONFLICT(number) DO UPDATE SET name=excluded.name,filed=excluded.filed,inventors=excluded.inventors,tags=excluded.tags',
                             (number,body['name'].strip(),body['filed'],body['inventors'].strip(),keyword_list(body['tags'])))
                data={'number':number}
            elif method=='POST' and op=='member':
                body=handler.read_json()
                conn.execute('BEGIN IMMEDIATE')
                if conn.execute('SELECT id FROM patents WHERE application_number=?',(body['applicationNumber'].strip(),)).fetchone():
                    raise ValueError('该申请号已存在。')
                data={'id':upsert_patent(conn,body)}
            elif method=='POST' and op=='move':
                family=handler.read_json()['family']
                if not any(f['number']==family for f in catalog(conn)):
                    raise ValueError('请选择已有家族。')
                conn.execute(f'UPDATE {table} SET family_number=? WHERE id=?',(family,record_id))
                data={'family':family}
            elif method=='GET' and op=='attachments':
                data={'items':family_attachments(conn,q['family'],q['section'])}
            elif method=='GET' and op=='sheet':
                if 'family' in q:
                    if not family_exists(conn,q['family']):
                        raise FileNotFoundError('专利家族不存在。')
                    root=family_file_root(q['family'])
                else:
                    root,_,_=inspect(record_id,scope=='library')
                path=resolve(root,q['path'])
                if path.suffix.lower()!='.xlsx' or path.stat().st_size>10*1024*1024:
                    raise ValueError('表格预览支持 10 MB 以内的 XLSX。')
                with zipfile.ZipFile(path) as archive:
                    if sum(i.file_size for i in archive.infolist())>64*1024*1024:
                        raise ValueError('表格展开后过大，请下载查看。')
                data={'sheets':{name:[r[:40] for r in rows[:200]] for name,rows in xlsx_matrices(path.read_bytes()).items()}}
            elif method=='GET' and op=='word':
                data={'paragraphs':manuscript(record_id,scope,q['path'])}
            elif (method=='GET' and op in ('word-reader','word-image','word-labels')
                  or method=='POST' and op=='word-label-box'):
                root, _, _ = inspect(record_id, scope=='library')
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
                        data=image_labels(image)
                        overridden={label['key'] for label in manual}
                        data['labels']=manual+[label for label in data['labels'] if label['key'] not in overridden]
                        data['version']=version
            elif op in ('drafts','select','compare'):
                all_members=family_members(conn)
                current=next((m for m in all_members if m['scope']==scope and m['id']==record_id),None)
                if not current:
                    raise ValueError('专利记录不存在。')
                files=[file for m in all_members if m['family']==current['family'] for file in word_files(m)]
                mains=[f for f in files if f['scope']==scope and f['id']==record_id and f['role']=='一年期定稿']
                main,prior=conn.execute(f'SELECT main_draft,prior_draft FROM {table} WHERE id=?',(record_id,)).fetchone()
                def identity(f):
                    return [f['scope'],f['id'],f['path']]
                if op=='select' and method=='POST':
                    body=handler.read_json()
                    main,previous=body['main'],body['prior']
                    if main and main not in [f['path'] for f in mains] or previous and previous not in [identity(f) for f in files]:
                        raise ValueError('文件已变更，请刷新。')
                    prior=json.dumps(previous)
                    conn.execute(f'UPDATE {table} SET main_draft=?,prior_draft=? WHERE id=?',(main,prior,record_id))
                elif method!='GET' or op=='select':
                    raise ValueError('请求方式错误。')
                primary=next((f for f in mains if f['path']==main),mains[0] if len(mains)==1 else None)
                prior_key=json.loads(prior) if prior else None
                baseline=next((f for f in files if identity(f)==prior_key and f!=primary),None)
                if op=='compare':
                    if not primary or not baseline:
                        raise ValueError('请选择一年期主稿和前案。')
                    data={'changes':changes(manuscript(baseline['id'],baseline['scope'],baseline['path']),
                                            manuscript(record_id,scope,primary['path']))}
                else:
                    data={'main':primary,'prior':baseline,'mains':mains,'files':files,'member':current}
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

"""Family profiles and the combined family document inventory."""
import uuid

from patent_dashboard.database import family_exists, family_members
from patent_dashboard.documents.catalog import FAMILY_SECTIONS, SECTIONS, entries, family_file_root, resolve
from patent_dashboard.documents.legacy_pdf import inspect_document
from patent_dashboard.documents.storage import FILE_LOCK
from patent_dashboard.items import keyword_list


def preserve_family_archive(conn, number, *, writing=False):
    if conn.execute('SELECT 1 FROM family_profiles WHERE number=?', (number,)).fetchone():
        return
    root = family_file_root(number, conn)
    if not writing and not (root.is_dir() and any(root.iterdir())):
        return
    members = family_members(conn, number)
    if not members:
        return
    first = members[0]
    inventors = ' '.join(dict.fromkeys(name for member in members for name in (member['inventors'] or '').split()))
    conn.execute('INSERT INTO family_profiles(number,name,filed,inventors,tags,archive_only) VALUES(?,?,?,?,?,1) ON CONFLICT(number) DO NOTHING',
                 (number, first['familyName'] or first['title'],
                  next((member['filed'] for member in members if member['filed']), ''), inventors, ''))


def family_attachments(conn, number, section):
    if section not in FAMILY_SECTIONS:
        raise ValueError('家族资料类别无效。')
    if not family_exists(conn, number):
        raise FileNotFoundError('专利家族不存在。')
    root = family_file_root(number, conn)
    result = [dict(file, family=number) for file in entries(root, resolve(root, section), '', recursive=True)
              if not file['folder']]
    seen = {root}
    for member in family_members(conn, number):
        try:
            folder, _, _ = inspect_document(member['id'], member['scope']=='library')
        except FileNotFoundError:
            continue
        if folder in seen:
            continue
        seen.add(folder)
        result.extend(dict(file, id=member['id'], scope=member['scope'], member=member['number'])
                      for file in entries(folder, resolve(folder, section), '', recursive=True)
                      if not file['folder'])
    return result


def family_inventory(conn, number):
    if not family_exists(conn, number):
        raise FileNotFoundError('专利家族不存在。')
    shared = family_file_root(number, conn)
    files = [dict(file, family=number) for file in entries(shared, shared, '', recursive=True) if not file['folder']]
    for member in family_members(conn, number):
        try:
            root, _, original = inspect_document(member['id'], member['scope']=='library')
        except FileNotFoundError:
            continue
        owner = dict(id=member['id'], scope=member['scope'], member=member['number'] or member['title'])
        files.extend(dict(file, **owner) for file in entries(root, root, '', recursive=True) if not file['folder'])
        if original:
            files.append(dict(owner, name=original['file_name'], path='', original=True))
    for file in files:
        folder, _, _ = file['path'].partition('/')
        file['type'] = '原有 PDF' if file.get('original') else folder if folder in SECTIONS else '其他资料'
    order = ('一年期定稿','前案','公开版','授权版','审查','年费','原有 PDF','其他资料')
    return sorted(files, key=lambda item: (order.index(item['type']), item.get('member', ''), item['name'].casefold()))


def save_profile(conn, body):
    number, name = body['number'].strip(), body['name'].strip()
    if not number or not name:
        raise ValueError('请填写家族编号和简要名称。')
    previous = body.get('previousNumber')
    with FILE_LOCK, conn:
        conn.execute('BEGIN IMMEDIATE')
        if previous is not None and not family_exists(conn, previous):
            raise FileNotFoundError('原家族不存在，请刷新页面。')
        if body.get('create') or previous is not None and previous != number:
            if family_exists(conn, number):
                raise ValueError('这个家族编号已存在，请使用其他编号。')
        if previous is not None and previous != number:
            dest = family_file_root(number, conn)
            if dest.exists() and any(dest.iterdir()):
                raise ValueError('新编号下已有资料，请使用其他编号。')
            storage_key = family_file_root(previous, conn).name
            # Keep the files in place. Reserve a separate folder if the old number is reused.
            conn.execute('DELETE FROM family_file_keys WHERE number IN (?,?)', (previous,number))
            conn.executemany('INSERT INTO family_file_keys VALUES (?,?)',
                             [(previous,uuid.uuid4().hex),(number,storage_key)])
            conn.execute('UPDATE reading_items SET family_number=? '
                         "WHERE coalesce(nullif(family_number,''),'未归档文献')=?", (number,previous))
            conn.execute('DELETE FROM family_profiles WHERE number=?', (previous,))
        conn.execute("UPDATE patents SET family_number=?,family_name=? "
                     "WHERE coalesce(nullif(family_number,''),application_number)=?",
                     (number,name,previous if previous is not None else number))
        conn.execute('INSERT INTO family_profiles(number,name,filed,inventors,tags) VALUES(?,?,?,?,?) ON CONFLICT(number) DO UPDATE SET '
                     'name=excluded.name,filed=excluded.filed,inventors=excluded.inventors,tags=excluded.tags,archive_only=0',
                     (number,name,body['filed'],body['inventors'].strip(),keyword_list(body['tags'])))
    return {'number':number}

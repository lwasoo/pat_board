"""Local patent metadata and persistent keywords."""
from contextlib import closing
import re
from patent_dashboard.database import connect, SELECT_SQL


def item(item_id, library):
    with closing(connect()) as conn:
        if library:
            row = conn.execute('SELECT id, title, tags, publication_number AS publicationNumber FROM reading_items WHERE id=?', (item_id,)).fetchone()
        else:
            row = conn.execute(SELECT_SQL + ' WHERE p.id=?', (item_id,)).fetchone()
    if not row:
        raise FileNotFoundError('阅读条目不存在或已删除。')
    return dict(row)


def keyword_list(value):
    if not isinstance(value, str):
        raise ValueError('请输入标签。')
    names = {}
    for part in re.split(r'[,，、;；\n\r]+', value):
        name = ' '.join(part.split())
        if name:
            names.setdefault(name.casefold(), name)
    if len(names) > 5:
        raise ValueError('家族或专利各最多保存 5 个标签，请删除多余的标签。')
    return '，'.join(names.values())


def update_tags(item_id, library, payload):
    tags = keyword_list(payload.get('tags'))
    table = 'reading_items' if library else 'patents'
    with closing(connect()) as conn, conn:
        saved = conn.execute(f'UPDATE {table} SET tags=? WHERE id=? AND tags=?',
                             (tags, item_id, payload.get('previous'))).rowcount
        if not saved:
            raise ValueError('记录已变更，请刷新页面后重新编辑标签。')
    return {'tags': tags}


def list_items():
    with closing(connect()) as conn:
        rows = [dict(row) for row in conn.execute('''SELECT r.id, r.title, r.tags, r.publication_number AS publicationNumber,
            d.file_name AS fileName, 'library' AS scope FROM reading_items r
            LEFT JOIN reading_documents d ON d.patent_id=r.id ORDER BY r.id DESC''')]
        rows += [dict(row) for row in conn.execute('''SELECT p.id,p.title,p.tags,p.publication_number AS publicationNumber,
            d.file_name AS fileName,'ledger' AS scope FROM patents p JOIN patent_documents d ON d.patent_id=p.id
            ORDER BY p.id DESC''')]
    return rows


def create_item(payload):
    title = str(payload.get('title') or '').strip()[:500]
    number = str(payload.get('publicationNumber') or '').strip()[:100]
    if not title and not number:
        raise ValueError('请输入标题或公开号。')
    with closing(connect()) as conn, conn:
        result = conn.execute('INSERT INTO reading_items(title,publication_number) VALUES(?,?)', (title or number, number))
        item_id = result.lastrowid
    return item(item_id, True)

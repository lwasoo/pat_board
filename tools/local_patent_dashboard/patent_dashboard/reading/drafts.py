"""Find, select and compare manuscripts belonging to a patent family."""
import json

from patent_dashboard.database import family_members
from patent_dashboard.documents.catalog import entries, resolve
from patent_dashboard.documents.legacy_pdf import inspect_document
from patent_dashboard.reading.word import changes, paragraphs


def word_files(member):
    root,_,_ = inspect_document(member['id'], member['scope']=='library')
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
    root,_,_ = inspect_document(record_id,scope=='library')
    return paragraphs(resolve(root,name))


def load_drafts(conn, scope, record_id, selection=None):
    members = family_members(conn)
    current = next((member for member in members if member['scope'] == scope and member['id'] == record_id), None)
    if not current:
        raise ValueError('专利记录不存在。')

    files = [
        file
        for member in members
        if member['family'] == current['family']
        for file in word_files(member)
    ]
    mains = [
        file for file in files
        if file['scope'] == scope and file['id'] == record_id and file['role'] == '一年期定稿'
    ]
    table = 'reading_items' if scope == 'library' else 'patents'
    main, prior = conn.execute(
        f'SELECT main_draft,prior_draft FROM {table} WHERE id=?', (record_id,)
    ).fetchone()

    def identity(file):
        return [file['scope'], file['id'], file['path']]

    if selection is not None:
        main, previous = selection
        if main and main not in [file['path'] for file in mains]:
            raise ValueError('文件已变更，请刷新。')
        if previous and previous not in [identity(file) for file in files]:
            raise ValueError('文件已变更，请刷新。')
        prior = json.dumps(previous)
        conn.execute(f'UPDATE {table} SET main_draft=?,prior_draft=? WHERE id=?', (main, prior, record_id))

    default_main = mains[0] if len(mains) == 1 else None
    primary = next((file for file in mains if file['path'] == main), default_main)
    prior_key = json.loads(prior) if prior else None
    baseline = next((file for file in files if identity(file) == prior_key and file != primary), None)
    return {'main': primary, 'prior': baseline, 'mains': mains, 'files': files, 'member': current}


def compare_drafts(drafts):
    main, prior = drafts['main'], drafts['prior']
    if not main or not prior:
        raise ValueError('请选择一年期主稿和前案。')
    return changes(
        manuscript(prior['id'], prior['scope'], prior['path']),
        manuscript(main['id'], main['scope'], main['path']),
    )

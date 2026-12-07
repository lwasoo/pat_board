"""Plan workbook imports before applying them to the local register."""
import hashlib
import json
from contextlib import closing

from patent_dashboard.database import SELECT_SQL, connect, upsert_imported_fee, upsert_patent
from patent_dashboard.excel.workbook import PATENT_COLUMNS, parse_import_xlsx
from patent_dashboard.validation import clean_text, normalized_patent


def import_workbook(data, *, preview=False, confirmed=None):
    rows, fees = parse_import_xlsx(data, track_rows=True)
    if not rows and not fees:
        raise ValueError('未在专利或费用工作表中找到可导入的数据。')
    if len(rows) > 5000 or len(fees) > 20000:
        raise ValueError('单次最多导入 5000 件专利和 20000 条费用。')

    with closing(connect()) as conn, conn:
        # Keep the checked preview and writes on the same database snapshot.
        conn.execute('BEGIN' if preview else 'BEGIN IMMEDIATE')
        saved_patents = []
        incoming = {}
        items = []
        skipped = []
        counts = dict(added=0, updated=0, unchanged=0)
        for row in rows:
            number = clean_text(row.get('applicationNumber'))
            label = dict(location=row.get('location', ''), applicationNumber=number, title=row.get('title', ''))
            old = conn.execute(SELECT_SQL + ' WHERE p.application_number=?', (number,)).fetchone()
            try:
                if row.get('issue') or not number:
                    raise ValueError(row.get('issue', '缺少申请号'))
                merged = normalized_patent({**(dict(old) if old else {}), **row})
            except ValueError as error:
                skipped.append(dict(label, reason=str(error)))
                continue
            family = merged['familyNumber'] or number
            if old:
                before = normalized_patent(dict(old))
                before_family = before['familyNumber'] or number
                changes = []
                for name, field in PATENT_COLUMNS:
                    previous, new = (before_family, family) if field == 'familyNumber' else (before[field], merged[field])
                    if previous != new:
                        changes.append(dict(field=name, before=previous, after=new))
                if not changes:
                    counts['unchanged'] += 1
                    continue
                counts['updated'] += 1
                items.append(dict(label, title=merged['title'], changes=changes, family=family))
            else:
                counts['added'] += 1
                items.append(dict(label, title=merged['title'], changes=[], family=family))
            incoming[number] = merged

        accepted_fees = []
        for fee in fees:
            number = fee['applicationNumber']
            if not number or not fee.get('feeType'):
                reason = '费用缺少关联申请号或费用类型'
            elif number not in incoming and not conn.execute('SELECT 1 FROM patents WHERE application_number=?', (number,)).fetchone():
                reason = '费用找不到对应专利'
            else:
                accepted_fees.append(fee)
                continue
            skipped.append(dict(location=fee.get('location', ''), applicationNumber=number,
                                title=fee.get('feeType', ''), reason=reason))

        result = dict(**counts, imported=len(incoming), feeImported=len(accepted_fees),
                      feeSkipped=len(fees) - len(accepted_fees), skipped=skipped)
        if preview or confirmed is not None:
            snapshot = json.dumps([result, items, incoming, accepted_fees], ensure_ascii=False, sort_keys=True)
            token = hashlib.sha256(data + snapshot.encode()).hexdigest()
            if preview:
                return dict(result, items=items, token=token), 200
            if confirmed != token:
                return {'error': '本地记录有变化，请重新查看导入预览。'}, 409

        for number, row in incoming.items():
            patent_id = upsert_patent(conn, row, 'excel')
            saved_patents.append(dict(id=patent_id, applicationNumber=number))
        for fee in accepted_fees:
            patent = conn.execute('SELECT id FROM patents WHERE application_number=?', (fee['applicationNumber'],)).fetchone()
            upsert_imported_fee(conn, int(patent[0]), fee)
        return dict(result, patents=saved_patents), 200

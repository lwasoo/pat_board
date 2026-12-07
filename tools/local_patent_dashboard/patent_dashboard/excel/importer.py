"""Plan workbook imports before applying them to the local register."""
import hashlib
import json
import re
from collections import Counter, defaultdict, deque
from contextlib import closing

from patent_dashboard.database import FEE_FIELDS, SELECT_SQL, connect, fee_values, save_imported_fee, upsert_patent
from patent_dashboard.excel.workbook import FEE_COLUMNS, PATENT_COLUMNS, parse_import_xlsx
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

        fee_changes, fee_unchanged, fee_skipped = plan_fees(conn, fees, incoming)
        skipped.extend(fee_skipped)
        fee_updated = sum(change['feeId'] is not None for change in fee_changes)
        result = dict(**counts, imported=len(incoming), feeImported=len(fee_changes), feeUnchanged=fee_unchanged,
                      feeAdded=len(fee_changes) - fee_updated, feeUpdated=fee_updated,
                      feeSkipped=len(fee_skipped), skipped=skipped)
        if preview or confirmed is not None:
            snapshot = json.dumps([result, items, incoming, fee_changes], ensure_ascii=False, sort_keys=True)
            token = hashlib.sha256(data + snapshot.encode()).hexdigest()
            if preview:
                fee_names = {key: name for name, key in FEE_COLUMNS}
                fee_updates = []
                for change in fee_changes:
                    if change['before'] is None:
                        continue
                    edits = [dict(field=fee_names[key], before=change['before'][column], after=value)
                             for (column, key, _), value in zip(FEE_FIELDS, change['values'])
                             if value != change['before'][column]]
                    fee_updates.append(dict(location=change['location'], applicationNumber=change['number'],
                                            title=change['values'][0], changes=edits))
                return dict(result, items=items, feeUpdates=fee_updates, token=token), 200
            if confirmed != token:
                return {'error': '本地记录有变化，请重新查看导入预览。'}, 409

        for number, row in incoming.items():
            patent_id = upsert_patent(conn, row, 'excel')
            saved_patents.append(dict(id=patent_id, applicationNumber=number))
        for change in fee_changes:
            patent = conn.execute('SELECT id FROM patents WHERE application_number=?', (change['number'],)).fetchone()
            save_imported_fee(conn, patent[0], change['values'], fee_id=change['feeId'],
                              record_key=change['recordKey'], source_key=change['sourceKey'])
        return dict(result, patents=saved_patents), 200


def plan_fees(conn, fees, incoming):
    changes, skipped = [], []
    unchanged = 0
    by_number = {}
    occurrences = Counter()
    record_keys = set()
    used_ids = set()
    for fee in sorted(fees, key=lambda fee: not fee.get('recordKey')):
        number = fee.get('applicationNumber', '')
        values = fee_values(fee)
        record_key = fee.get('recordKey') or None
        reason = fee.get('issue')
        if not reason and (not number or not fee.get('feeType')):
            reason = '费用缺少关联申请号或费用类型'
        if not reason and record_key and not re.fullmatch(r'[0-9a-f]{32}', record_key):
            reason = '记录编号无效；新增费用请留空'
        if not reason and record_key and record_key in record_keys:
            reason = '记录编号在表内重复'
        if not reason:
            if number not in by_number:
                patent = conn.execute('SELECT id FROM patents WHERE application_number=?', (number,)).fetchone()
                patent_id = patent[0] if patent else None
                exact = defaultdict(deque)
                legacy_manual = defaultdict(deque)
                if patent:
                    for row in conn.execute('SELECT * FROM fees WHERE patent_id=? ORDER BY id', (patent_id,)):
                        old_values = tuple(row[column] for column, _, _ in FEE_FIELDS)
                        exact[old_values].append(row)
                        if row['source'] == 'manual' and (row['source_key'] or '').startswith(
                                ('ledger:', 'legacy:', 'summary:', 'summarydue:')):
                            legacy_manual[old_values[:6]].append(row)
                by_number[number] = patent_id, exact, legacy_manual
            patent_id, exact, legacy_manual = by_number[number]
            if patent_id is None and number not in incoming:
                reason = '费用找不到对应专利'
        if not reason:
            source_key = None
            if record_key:
                record_keys.add(record_key)
                old = conn.execute('SELECT * FROM fees WHERE record_key=?', (record_key,)).fetchone()
            else:
                identity = json.dumps([number, *values], ensure_ascii=False, separators=(',', ':'))
                occurrences[identity] += 1
                source_key = f"v2:{hashlib.sha256(identity.encode()).hexdigest()}:{occurrences[identity]}"
                old = conn.execute('SELECT * FROM fees WHERE source_key=?', (source_key,)).fetchone()
                if old is None:
                    for matches in (exact[values], legacy_manual[values[:6]]):
                        while matches and matches[0]['id'] in used_ids:
                            matches.popleft()
                        if matches:
                            old = matches.popleft()
                            break
            if old is not None:
                old_values = tuple(old[column] for column, _, _ in FEE_FIELDS)
                if record_key:
                    values = fee_values({**{field: old[column] for column, field, _ in FEE_FIELDS}, **fee})
                if old['patent_id'] != patent_id:
                    reason = '费用记录已关联其他专利，请核对申请号'
                else:
                    used_ids.add(old['id'])
                    if old_values == values or (not record_key and old['source'] == 'excel'):
                        unchanged += 1
                        continue
                    if old['source'] == 'manual':
                        reason = '费用已在看板手工编辑，请在看板内修改'
            if not reason and values[6] == '待缴费' and not values[2]:
                reason = '待缴费用缺少缴费期限'
            if not reason:
                changes.append(dict(number=number, values=values, feeId=old['id'] if old else None,
                                    recordKey=record_key, sourceKey=source_key, before=dict(old) if old else None,
                                    location=fee.get('location', '')))
                continue
        skipped.append(dict(location=fee.get('location', ''), applicationNumber=number,
                            title=fee.get('feeType', ''), reason=reason))
    return changes, unchanged, skipped

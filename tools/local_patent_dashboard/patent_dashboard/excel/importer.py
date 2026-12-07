"""Plan workbook imports before applying them to the local register."""
import hashlib
import json
import re
from collections import Counter, defaultdict, deque
from contextlib import closing

from patent_dashboard.database import FEE_FIELDS, connect, fee_values, matching_patents, save_imported_fee, upsert_patent
from patent_dashboard.excel.workbook import FEE_COLUMNS, PATENT_COLUMNS, parse_import_xlsx
from patent_dashboard.validation import clean_text, normalized_patent, number_key


def import_workbook(data, *, preview=False, confirmed=None, choices=None):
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
        seen_numbers = set()
        for row in rows:
            number = clean_text(row.get('applicationNumber'))
            label = dict(location=row.get('location', ''), applicationNumber=number, title=row.get('title', ''))
            try:
                if row.get('issue') or not number:
                    raise ValueError(row.get('issue', '缺少申请号'))
                key = number_key(number)
                if key in seen_numbers:
                    raise ValueError('此申请号在表内重复，请核对两行内容。')
                matches = matching_patents(conn, number)
                if len(matches) > 1:
                    raise ValueError('本地有多件专利使用同一申请号，请先在首页核对。')
                old = matches[0] if matches else None
                if old:
                    number = old['applicationNumber']
                merged = normalized_patent({**(dict(old) if old else {}), **row, 'applicationNumber':number})
                seen_numbers.add(key)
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
            incoming[key] = merged

        planned = plan_fees(conn, fees, incoming)
        result = import_result(counts, incoming, skipped, planned)
        fee_changes, _, _, conflicts = planned
        if preview or confirmed is not None:
            snapshot = json.dumps([result, items, incoming, fee_changes, conflicts], ensure_ascii=False, sort_keys=True)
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
                for conflict in conflicts:
                    for candidate in conflict['existing']:
                        del candidate['snapshot']
                return dict(result, items=items, feeUpdates=fee_updates, feeConflicts=conflicts, token=token), 200
            if confirmed != token:
                return {'error': '本地记录有变化，请重新查看导入预览。'}, 409

        if choices is not None or conflicts:
            choices = {} if choices is None else choices
            if not isinstance(choices, dict) or (choices and confirmed is None):
                raise ValueError('请先查看导入预览。')
            by_row = {str(conflict['index']):conflict for conflict in conflicts}
            for index, choice in choices.items():
                conflict = by_row.get(index)
                if not conflict or (choice != 'add' and (
                    type(choice) is not int or not any(
                        item['id'] == choice and item['editable'] for item in conflict['existing']
                    )
                )):
                    raise ValueError('费用处理选择已失效，请重新查看预览。')
            planned = plan_fees(conn, fees, incoming, choices)
            result = import_result(counts, incoming, skipped, planned)
            fee_changes = planned[0]
        for row in incoming.values():
            number = row['applicationNumber']
            patent_id = upsert_patent(conn, row, 'excel')
            saved_patents.append(dict(id=patent_id, applicationNumber=number))
        for change in fee_changes:
            patent = conn.execute('SELECT id FROM patents WHERE application_number=?', (change['number'],)).fetchone()
            save_imported_fee(conn, patent[0], change['values'], fee_id=change['feeId'],
                              record_key=change['recordKey'], source_key=change['sourceKey'])
        return dict(result, patents=saved_patents), 200


def import_result(counts, incoming, skipped, planned):
    changes, unchanged, fee_skipped, conflicts = planned
    updated = sum(change['feeId'] is not None for change in changes)
    return dict(**counts, imported=len(incoming), feeImported=len(changes), feeUnchanged=unchanged,
                feeAdded=len(changes)-updated, feeUpdated=updated, feeSkipped=len(fee_skipped),
                feePending=len(conflicts), skipped=skipped+fee_skipped)


def fee_group(values):
    return ' '.join(values[0].casefold().split()), values[2]


def show_fee(values):
    return {key:value for (_, key, _), value in zip(FEE_FIELDS, values)}


def plan_fees(conn, fees, incoming, choices=None):
    changes, skipped, conflicts = [], [], []
    unchanged = 0
    by_number = {}
    occurrences = Counter()
    record_keys = set()
    used_ids = set()
    for index, fee in sorted(enumerate(fees), key=lambda item: not item[1].get('recordKey')):
        reported_number = fee.get('applicationNumber', '')
        number = reported_number
        key = number_key(number)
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
            if key not in by_number:
                matches = matching_patents(conn, number)
                patent = matches[0] if len(matches) == 1 else None
                patent_id = patent['id'] if patent else None
                stored_number = patent['applicationNumber'] if patent else incoming.get(key, {}).get('applicationNumber', number)
                exact = defaultdict(deque)
                legacy_manual = defaultdict(deque)
                related = defaultdict(list)
                if patent:
                    for row in conn.execute('SELECT * FROM fees WHERE patent_id=? ORDER BY id', (patent_id,)):
                        old_values = tuple(row[column] for column, _, _ in FEE_FIELDS)
                        exact[old_values].append(row)
                        related[fee_group(old_values)].append((row, old_values))
                        if row['source'] == 'manual' and (row['source_key'] or '').startswith(
                                ('ledger:', 'legacy:', 'summary:', 'summarydue:')):
                            legacy_manual[old_values[:6]].append(row)
                by_number[key] = (len(matches), patent_id, stored_number, exact, legacy_manual, related)
            count, patent_id, number, exact, legacy_manual, related = by_number[key]
            if count > 1:
                reason = '本地有多件专利使用同一申请号，请先在首页核对。'
            elif patent_id is None and key not in incoming:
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
            replace = False
            if (old is None and not record_key and related[fee_group(values)]
                    and (values[6] != '待缴费' or values[2])):
                candidates = related[fee_group(values)]
                choice = (choices or {}).get(str(index))
                if choice is None:
                    choices_for_row = [
                        dict(id=row['id'], editable=row['source']=='excel' and row['id'] not in used_ids,
                             fee=show_fee(previous), snapshot=dict(row)) for row, previous in candidates
                    ]
                    if choices is None:
                        conflicts.append(dict(index=index, applicationNumber=number, location=fee.get('location',''),
                                              incoming=show_fee(values), existing=choices_for_row))
                    else:
                        skipped.append(dict(location=fee.get('location',''), applicationNumber=number,
                                            title=values[0], reason='疑似同一笔费用，已跳过'))
                    continue
                if choice != 'add':
                    old = next((row for row, _ in candidates if row['id'] == choice
                                and row['source']=='excel' and row['id'] not in used_ids), None)
                    if old is None:
                        raise ValueError('同一笔费用只能更新一次，请重新选择。')
                    replace = True
            if old is not None:
                old_values = tuple(old[column] for column, _, _ in FEE_FIELDS)
                if record_key:
                    values = fee_values({**{field: old[column] for column, field, _ in FEE_FIELDS}, **fee})
                if old['patent_id'] != patent_id:
                    reason = '费用记录已关联其他专利，请核对申请号'
                else:
                    used_ids.add(old['id'])
                    if old_values == values or (not record_key and not replace and old['source'] == 'excel'):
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
        skipped.append(dict(location=fee.get('location', ''), applicationNumber=reported_number,
                            title=fee.get('feeType', ''), reason=reason))
    return changes, unchanged, skipped, conflicts

"""HTTP endpoints for the patent ledger, Excel transfers and fee records."""
import json
import sqlite3
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from contextlib import closing
from datetime import datetime

from patent_dashboard.config import MAX_XLSX_SIZE
from patent_dashboard.database import SELECT_SQL, connect, matching_patents, upsert_patent
from patent_dashboard.documents.legacy_pdf import remove_managed_document
from patent_dashboard.excel.importer import import_workbook
from patent_dashboard.excel.workbook import build_xlsx
from patent_dashboard.validation import clean_text, normalized_patent, number_key


XLSX_MIME_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def read_ledger(handler, route):
    if route.path == "/api/patents":
        with closing(connect()) as conn:
            rows = [dict(row) for row in conn.execute(SELECT_SQL + " ORDER BY p.application_date DESC, p.id DESC")]
        handler.json_response({"patents": rows})
        return True
    if route.path == "/api/patents/template":
        handler.bytes_response(build_xlsx([], [], True), XLSX_MIME_TYPE, "专利导入模板.xlsx")
        return True
    if route.path == "/api/patents/export":
        requested = {int(v) for v in urllib.parse.parse_qs(route.query).get("ids", [""])[0].split(",") if v.isdigit()}
        with closing(connect()) as conn:
            patents = [dict(row) for row in conn.execute(SELECT_SQL + " ORDER BY p.application_date DESC, p.id DESC")]
            if requested:
                patents = [row for row in patents if row["id"] in requested]
            selected = {row["id"] for row in patents}
            fees = [dict(row) for row in conn.execute("""SELECT f.id, f.patent_id AS patentId,
            p.application_number AS applicationNumber, p.title AS patentTitle, f.fee_type AS feeType,
            f.fee_region AS feeRegion, f.due_date AS dueDate, f.amount, f.raw_value AS rawValue,
            f.currency, f.status, f.paid_date AS paidDate, f.note, f.record_key AS recordKey
            FROM fees f JOIN patents p ON p.id=f.patent_id ORDER BY f.due_date""") if row["patentId"] in selected]
        stamp = datetime.now().strftime("%Y%m%d")
        handler.bytes_response(build_xlsx(patents, fees), XLSX_MIME_TYPE, f"专利台账导出-{stamp}.xlsx")
        return True
    if route.path == "/api/fees":
        family = urllib.parse.parse_qs(route.query).get("family", [None])[0]
        with closing(connect()) as conn:
            rows = [dict(row) for row in conn.execute("""SELECT f.id, f.patent_id AS patentId,
            p.application_number AS applicationNumber, p.title AS patentTitle,
            f.fee_type AS feeType, f.fee_region AS feeRegion, f.due_date AS dueDate,
            f.amount, f.raw_value AS rawValue, f.currency,
            f.status, f.paid_date AS paidDate, f.note
            FROM fees f JOIN patents p ON p.id=f.patent_id
            WHERE (? IS NULL OR coalesce(nullif(p.family_number,''),p.application_number)=?)
            ORDER BY CASE f.status WHEN '已逾期' THEN 0 WHEN '待缴费' THEN 1 ELSE 2 END, f.due_date, f.id""",
            (family,family))]
        handler.json_response({"fees": rows})
        return True
    return False


def create_ledger_record(handler, route):
    try:
        if route.path == "/api/patents/import":
            payload = handler.read_json()
            rows = payload.get("rows") if isinstance(payload.get("rows"), list) else []
            if not rows:
                raise ValueError("没有可导入的记录。")
            saved = []
            with closing(connect()) as conn, conn:
                for row in rows[:500]:
                    patent_id = upsert_patent(conn, row, clean_text(payload.get("source"), "import"))
                    saved.append({"id": patent_id, "applicationNumber": clean_text(row.get("applicationNumber"))})
            return handler.json_response({"imported": len(saved), "patents": saved})
        if route.path == "/api/patents/excel":
            length = int(handler.headers.get("Content-Length", "0") or 0)
            prefix = int(handler.headers.get("X-Fee-Choice-Bytes", "0") or 0)
            if not 0 <= prefix <= 1024 * 1024 or not 0 < length - prefix <= MAX_XLSX_SIZE:
                raise ValueError("Excel 文件为空或超过 10 MB。")
            choices = json.loads(handler.rfile.read(prefix)) if prefix else None
            data = handler.rfile.read(length - prefix)
            query = urllib.parse.parse_qs(route.query)
            result, status = import_workbook(data, preview=query.get('preview') == ['1'],
                                             confirmed=handler.headers.get('X-Import-Preview'), choices=choices)
            return handler.json_response(result, status)
        if route.path == "/api/patents":
            payload = handler.read_json()
            with closing(connect()) as conn, conn:
                create = urllib.parse.parse_qs(route.query).get("create") == ["1"]
                patent_id = upsert_patent(conn, payload, create_only=create)
                row = dict(conn.execute(SELECT_SQL + " WHERE p.id=?", (patent_id,)).fetchone())
            return handler.json_response({"patent": row}, 201)
        if route.path == "/api/fees":
            payload = handler.read_json()
            patent_id = int(payload.get("patentId") or 0)
            due_date = clean_text(payload.get("dueDate"))
            status = clean_text(payload.get("status"), "待缴费")
            if patent_id <= 0 or (status == "待缴费" and not due_date):
                raise ValueError("请选择专利；待缴费用还需要填写缴费期限。")
            with closing(connect()) as conn, conn:
                if not conn.execute("SELECT 1 FROM patents WHERE id=?", (patent_id,)).fetchone():
                    raise ValueError("专利记录不存在。")
                result = conn.execute("""INSERT INTO fees(patent_id,fee_type,fee_region,due_date,amount,raw_value,currency,status,paid_date,note,source)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (patent_id, clean_text(payload.get("feeType"), "年费"),
                clean_text(payload.get("feeRegion")), due_date, payload.get("amount") if payload.get("amount") is not None else None,
                clean_text(payload.get("rawValue")), clean_text(payload.get("currency"), "CNY"), status,
                clean_text(payload.get("paidDate")) or None, clean_text(payload.get("note")), "manual"))
                fee_id = int(result.lastrowid)
            return handler.json_response({"id": fee_id}, 201)
        handler.json_response({"error": "接口不存在。"}, 404)
    except (ValueError, json.JSONDecodeError, zipfile.BadZipFile, ET.ParseError, KeyError) as exc:
        handler.json_response({"error": str(exc)}, 400)
    except sqlite3.IntegrityError as exc:
        handler.json_response({"error": f"数据库保存失败：{exc}"}, 409)
    except Exception as exc:
        handler.json_response({"error": f"操作失败：{exc}"}, 500)


def update_patent(handler, route):
    if route.path != "/api/patents":
        return handler.json_response({"error": "接口不存在。"}, 404)
    try:
        patent_id = int(urllib.parse.parse_qs(route.query).get("id", ["0"])[0])
        row = normalized_patent(handler.read_json())
        with closing(connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            original = conn.execute("SELECT application_key FROM patents WHERE id=?", (patent_id,)).fetchone()
            key = number_key(row["applicationNumber"])
            if original and original[0] != key and matching_patents(conn, row["applicationNumber"]):
                return handler.json_response({"error": "申请号已存在。"}, 409)
            result = conn.execute("""UPDATE patents SET application_number=?, application_key=?, title=?, country_region=?, patent_type=?, application_date=?,
            publication_date=?, publication_number=?, grant_date=?, expiration_date=?, legal_status=?, department=?, product_line=?,
            family_number=?, family_name=?, inventors=?, owner=?, agent_reference=?, claim_count=?, independent_claim_count=?,
            page_count=?, cn_draft_status=?, foreign_draft_status=?, related_numbers=?, case_notes=?, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
            (row["applicationNumber"], key, row["title"], row["countryRegion"], row["patentType"], row["applicationDate"],
             row["publicationDate"] or None, row["publicationNumber"] or None, row["grantDate"] or None,
             row["expirationDate"] or None, row["legalStatus"],
             row["department"], row["productLine"], row["familyNumber"] or None,
             row["familyName"] or None, row["inventors"], row["owner"], row["agentReference"],
             row["claimCount"], row["independentClaimCount"], row["pageCount"], row["cnDraftStatus"],
             row["foreignDraftStatus"], row["relatedNumbers"], row["caseNotes"], patent_id))
            if not result.rowcount:
                return handler.json_response({"error": "记录不存在。"}, 404)
            saved = dict(conn.execute(SELECT_SQL + " WHERE p.id=?", (patent_id,)).fetchone())
        handler.json_response({"patent": saved})
    except (ValueError, json.JSONDecodeError) as exc:
        handler.json_response({"error": str(exc)}, 400)
    except sqlite3.IntegrityError:
        handler.json_response({"error": "申请号已存在。"}, 409)


def update_fee(handler, route):
    if route.path != "/api/fees":
        return handler.json_response({"error": "接口不存在。"}, 404)
    try:
        fee_id = int(urllib.parse.parse_qs(route.query).get("id", ["0"])[0])
        payload = handler.read_json()
        patent_id = int(payload.get("patentId") or 0)
        due_date = clean_text(payload.get("dueDate"))
        status = clean_text(payload.get("status"), "待缴费")
        if fee_id <= 0 or patent_id <= 0 or (status == "待缴费" and not due_date):
            raise ValueError("缴费记录不完整。")
        with closing(connect()) as conn, conn:
            result = conn.execute("""UPDATE fees SET patent_id=?,fee_type=?,fee_region=?,due_date=?,amount=?,raw_value=?,currency=?,status=?,paid_date=?,note=?,source='manual',updated_at=CURRENT_TIMESTAMP WHERE id=?""",
            (patent_id, clean_text(payload.get("feeType"), "年费"), clean_text(payload.get("feeRegion")), due_date,
             payload.get("amount") if payload.get("amount") is not None else None, clean_text(payload.get("rawValue")),
             clean_text(payload.get("currency"), "CNY"), status, clean_text(payload.get("paidDate")) or None,
             clean_text(payload.get("note")), fee_id))
            if not result.rowcount:
                return handler.json_response({"error": "缴费记录不存在。"}, 404)
        handler.json_response({"updated": True})
    except (ValueError, json.JSONDecodeError) as exc:
        handler.json_response({"error": str(exc)}, 400)


def delete_ledger_records(handler, route):
    try:
        query = urllib.parse.parse_qs(route.query)
        by_patent = route.path == "/api/fees" and bool(query.get("patentIds"))
        if by_patent:
            raw_ids = query.get("patentIds", [""])[0].split(",")
        else:
            raw_ids = query.get("ids", [""])[0].split(",") if query.get("ids") else query.get("id", ["0"])
        record_ids = sorted({int(value) for value in raw_ids if str(value).isdigit() and int(value) > 0})
        if not record_ids or len(record_ids) > 5000:
            raise ValueError("请选择要删除的记录，单次最多 5000 条。")
        placeholders = ",".join("?" for _ in record_ids)
        documents = []
        with closing(connect()) as conn, conn:
            if route.path == "/api/patents":
                documents = [row[0] for row in conn.execute(
                    f"SELECT object_path FROM patent_documents WHERE patent_id IN ({placeholders})", record_ids)]
                result = conn.execute(f"DELETE FROM patents WHERE id IN ({placeholders})", record_ids)
            elif route.path == "/api/fees":
                column = "patent_id" if by_patent else "id"
                result = conn.execute(f"DELETE FROM fees WHERE {column} IN ({placeholders})", record_ids)
            else:
                return handler.json_response({"error": "接口不存在。"}, 404)
        for object_path in documents:
            try:
                remove_managed_document(object_path)
            except OSError:
                pass
        handler.json_response({"deleted": int(result.rowcount)})
    except ValueError as exc:
        handler.json_response({"error": str(exc) or "编号无效。"}, 400)

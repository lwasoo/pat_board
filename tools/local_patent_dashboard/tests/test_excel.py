import io
import tempfile
import zipfile
import unittest
from contextlib import closing
from pathlib import Path

import patent_dashboard.config as config
import patent_dashboard.database as database
import patent_dashboard.excel.workbook as excel
from patent_dashboard.excel.importer import import_workbook


class ExcelRoundTripTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.old_paths = config.DATA_DIR, config.DB_PATH
        config.DATA_DIR = Path(self.temporary.name)
        config.DB_PATH = config.DATA_DIR / "patents.db"
        database.initialize_database()
        # Tests own their fixtures; production databases intentionally start empty.
        with closing(database.connect()) as connection:
            database.upsert_patent(connection, {
                "applicationNumber": "CN202510256707.7", "title": "测试专利",
                "applicationDate": "2025-01-01",
            })
            connection.commit()

    def tearDown(self):
        config.DATA_DIR, config.DB_PATH = self.old_paths
        self.temporary.cleanup()

    def test_inventors_survive_database_and_excel_round_trip(self):
        payload = {
            "applicationNumber": "TEST-INVENTOR-001",
            "title": "发明人字段测试",
            "countryRegion": "美国",
            "patentType": "发明",
            "applicationDate": "2026-09-16",
            "publicationDate": "2027-01-10",
            "expirationDate": "2046-09-16",
            "legalStatus": "审中",
            "inventors": "张三、李四",
            "agentReference": "PY-US-TEST",
            "claimCount": 18,
            "independentClaimCount": 2,
            "pageCount": 56,
            "cnDraftStatus": "获证",
            "foreignDraftStatus": "OA1",
            "relatedNumbers": "EP: EP123456A1",
            "caseNotes": "分案备注",
        }
        with closing(database.connect()) as connection, connection:
            patent_id = database.upsert_patent(connection, payload)
            row = dict(connection.execute(database.SELECT_SQL + " WHERE p.id=?", (patent_id,)).fetchone())
        self.assertEqual(row["inventors"], "张三、李四")
        self.assertEqual(row["agentReference"], "PY-US-TEST")
        self.assertEqual(row["claimCount"], 18)
        parsed = excel.parse_xlsx(excel.build_xlsx([row], []))
        self.assertEqual(parsed[0]["inventors"], "张三、李四")
        self.assertEqual(parsed[0]["countryRegion"], "美国")
        self.assertEqual(parsed[0]["expirationDate"], "2046-09-16")
        self.assertEqual(parsed[0]["caseNotes"], "分案备注")
        _, parsed_fees = excel.parse_import_xlsx(excel.build_xlsx([row], [{
            "applicationNumber": row["applicationNumber"], "patentTitle": row["title"],
            "feeRegion": "美国", "feeType": "第一年年费", "dueDate": "2027-09-16",
            "amount": 516, "rawValue": "516", "currency": "USD", "status": "待缴费",
            "paidDate": "", "note": "测试费用",
        }]))
        self.assertEqual(parsed_fees[0]["feeRegion"], "美国")
        self.assertEqual(parsed_fees[0]["amount"], 516.0)

    def test_legacy_fee_sheet_becomes_idempotent_fee_records(self):
        headers = [""] * 88
        headers[3] = "申请号"
        headers[9] = "发明专利申请费"
        headers[36] = "中代理费\nRMB"
        headers[46] = "后补文件"
        row = [""] * 88
        row[3] = "CN202510256707.7"
        row[9] = "135"
        row[36] = "5000"
        row[46] = "2026-01-24"
        fees = excel.parse_legacy_fees([headers, row])
        self.assertEqual(len(fees), 3)
        self.assertEqual(fees[0]["feeRegion"], "中国")
        self.assertEqual(fees[0]["amount"], 135.0)
        self.assertEqual(fees[2]["paidDate"], "2026-01-24")
        book = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(excel.build_xlsx([], [], template=True))) as original, zipfile.ZipFile(book, "w") as archive:
            for name in original.namelist():
                data = original.read(name)
                if name == "xl/workbook.xml":
                    data = data.decode().replace("缴费台账", "费用").encode()
                elif name == "xl/worksheets/sheet2.xml":
                    data = excel.worksheet_xml(headers, [row]).encode()
                archive.writestr(name, data)
        first, _ = import_workbook(book.getvalue())
        again, _ = import_workbook(book.getvalue())
        self.assertEqual(first["feeImported"], 3)
        self.assertEqual(again["feeUnchanged"], 3)
        self.assertEqual(again["feeImported"], 0)

    def test_anonymous_fees_survive_reordering_and_same_row_in_another_workbook(self):
        annual = dict(applicationNumber="CN202510256707.7", feeType="第3年年费",
                      dueDate="2028-02-01", amount=25600, status="待缴费")
        agent = dict(applicationNumber=annual["applicationNumber"], feeType="代理费", amount=0)
        for fees, expected in [([annual], 1), ([agent], 1), ([agent, annual], 0), ([annual, agent], 0)]:
            result, code = import_workbook(excel.build_xlsx([], fees))
            self.assertEqual(code, 200)
            self.assertEqual(result["feeImported"], expected)
        with closing(database.connect()) as conn:
            self.assertEqual([tuple(row) for row in conn.execute("SELECT fee_type,amount FROM fees ORDER BY id")],
                             [("第3年年费", 25600), ("代理费", 0)])

    def test_export_keeps_each_fee_and_stale_preview_cannot_reverse_manual_payment(self):
        fees = [
            dict(feeType="第3年年费", dueDate="2028-02-01", amount=25600, currency="USD", status="待缴费"),
            dict(feeType="第1年年费", dueDate="2026-02-01", amount=45, status="已缴费", paidDate="2026-01-30"),
            dict(feeType="代理费", feeRegion="日本", rawValue="原始备注", currency="JPY", note="第三方支付"),
            dict(feeType="延期费", dueDate="2027-02-01", amount=90, status="无需缴费"),
        ]
        for fee in fees:
            fee["applicationNumber"] = "CN202510256707.7"
        book = excel.build_xlsx([], fees)
        _, parsed = excel.parse_import_xlsx(book)
        self.assertEqual(len(parsed), 4)
        for expected, row in zip(fees, parsed):
            for key, value in expected.items():
                self.assertEqual(row[key], value)
        import_workbook(book)
        with closing(database.connect()) as conn:
            record_key = conn.execute("SELECT record_key FROM fees WHERE fee_type='第3年年费'").fetchone()[0]
        changed = excel.build_xlsx([], [{**fees[0], "recordKey": record_key, "amount": 26000}])
        original, _ = import_workbook(changed, preview=True)
        self.assertEqual(original["feeImported"], 1)
        with closing(database.connect()) as conn, conn:
            conn.execute("UPDATE fees SET status='已缴费', paid_date='2028-01-31', source='manual' WHERE record_key=?", (record_key,))
        _, code = import_workbook(changed, confirmed=original["token"])
        self.assertEqual(code, 409)
        refreshed, _ = import_workbook(changed, preview=True)
        self.assertEqual(refreshed["feeImported"], 0)
        again, _ = import_workbook(book)
        self.assertEqual(again["feeImported"], 0)
        with closing(database.connect()) as conn:
            self.assertEqual(tuple(conn.execute("SELECT status,paid_date,amount FROM fees WHERE record_key=?", (record_key,)).fetchone()),
                             ("已缴费", "2028-01-31", 25600))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM fees").fetchone()[0], 4)

    def test_application_number_matches_case_width_and_spacing(self):
        book = excel.build_xlsx([dict(applicationNumber='ｃｎ 202510256707.7', title='更正名称')], [
            dict(applicationNumber='cn 202510256707.7', feeType='年费', dueDate='2028-01-31', amount=0),
        ])
        result, code = import_workbook(book)
        self.assertEqual(code, 200)
        self.assertEqual((result["added"], result["updated"], result["feeAdded"]), (0, 1, 1))
        with closing(database.connect()) as conn:
            row = conn.execute("SELECT application_number,title FROM patents").fetchone()
            self.assertEqual(tuple(row), ('CN202510256707.7', '更正名称'))
            self.assertEqual(conn.execute("SELECT count(*) FROM patents").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT amount FROM fees").fetchone()[0], 0)

    def test_existing_application_aliases_are_reported_without_merging(self):
        with closing(database.connect()) as conn, conn:
            conn.execute("""INSERT INTO patents(application_number,title,patent_type,application_date,legal_status)
                         VALUES('cn 202510256707.7','旧记录','发明','','审中')""")
        database.initialize_database()
        with closing(database.connect()) as conn:
            groups = database.duplicate_applications(conn)
            self.assertEqual(len(groups), 1)
            self.assertEqual({row['number'] for row in groups[0]}, {'CN202510256707.7', 'cn 202510256707.7'})
        result, _ = import_workbook(excel.build_xlsx([dict(applicationNumber='CN202510256707.7', title='更正')], []))
        self.assertIn('多件专利', result["skipped"][0]["reason"])
        self.assertEqual(result["imported"], 0)

    def test_unkeyed_fee_conflict_defaults_to_skip_and_can_update_or_add(self):
        fee = dict(applicationNumber='CN202510256707.7', feeType='第3年年费', dueDate='2028-01-31', status='待缴费')
        import_workbook(excel.build_xlsx([], [dict(fee,amount=1800)]))
        book = excel.build_xlsx([], [dict(fee,amount=2000)])
        preview, _ = import_workbook(book, preview=True)
        conflict, = preview['feeConflicts']
        old, = conflict['existing']
        self.assertEqual(old['fee']['amount'], 1800)
        self.assertEqual(conflict['incoming']['amount'], 2000)
        result, _ = import_workbook(book,confirmed=preview['token'])
        self.assertEqual((result['feeSkipped'],result['feeImported']), (1,0))
        result, _ = import_workbook(book,confirmed=preview['token'],choices={str(conflict['index']):old['id']})
        self.assertEqual((result['feeAdded'],result['feeUpdated']), (0,1))
        book = excel.build_xlsx([], [dict(fee,amount=2500)])
        preview, _ = import_workbook(book, preview=True)
        conflict, = preview['feeConflicts']
        result, _ = import_workbook(book,confirmed=preview['token'],choices={str(conflict['index']):'add'})
        self.assertEqual((result['feeAdded'],result['feeUpdated']), (1,0))
        with closing(database.connect()) as conn:
            self.assertEqual([row[0] for row in conn.execute('SELECT amount FROM fees ORDER BY id')], [2000,2500])

    def test_workbook_limits_are_shared_by_import_and_preview(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
            with archive.open("oversized.xml", "w") as xml:
                block = b"x" * (1024 * 1024)
                for _ in range(65):
                    xml.write(block)
        with self.assertRaisesRegex(ValueError, "解压后过大"):
            import_workbook(data.getvalue())
        path = config.DATA_DIR / "oversized.xlsx"
        path.write_bytes(data.getvalue())
        with self.assertRaisesRegex(ValueError, "解压后过大"):
            excel.preview_xlsx(path)

    def test_sparse_sheet_does_not_allocate_columns_from_unbounded_cell_references(self):
        book = excel.build_xlsx([], [], template=True)
        output = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(book)) as source, zipfile.ZipFile(output, "w") as target:
            for name in source.namelist():
                xml = source.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    xml = xml.replace(b'r="A1"', b'r="XYZ1"', 1)
                target.writestr(name, xml)
        with self.assertRaisesRegex(ValueError, "512 列"):
            import_workbook(output.getvalue())



if __name__ == "__main__":
    unittest.main()

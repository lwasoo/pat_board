"""SQLite schema, migrations and patent/fee persistence."""
from __future__ import annotations

import sqlite3
from contextlib import closing

import patent_dashboard.config as settings
from patent_dashboard.validation import clean_text, normalized_patent, number_key


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS patents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  application_number TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  patent_type TEXT NOT NULL,
  country_region TEXT NOT NULL DEFAULT '中国',
  application_date TEXT NOT NULL,
  publication_date TEXT,
  publication_number TEXT,
  grant_date TEXT,
  expiration_date TEXT,
  legal_status TEXT NOT NULL,
  department TEXT NOT NULL DEFAULT '研发部',
  product_line TEXT NOT NULL DEFAULT '未归类',
  family_number TEXT,
  family_name TEXT,
  inventors TEXT NOT NULL DEFAULT '',
  owner TEXT NOT NULL DEFAULT '本公司',
  agent_reference TEXT NOT NULL DEFAULT '',
  claim_count INTEGER,
  independent_claim_count INTEGER,
  page_count INTEGER,
  cn_draft_status TEXT NOT NULL DEFAULT '',
  foreign_draft_status TEXT NOT NULL DEFAULT '',
  related_numbers TEXT NOT NULL DEFAULT '',
  case_notes TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'manual',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_patents_application_date ON patents(application_date);
CREATE INDEX IF NOT EXISTS idx_patents_status_type ON patents(legal_status, patent_type);
CREATE TABLE IF NOT EXISTS patent_documents (
  patent_id INTEGER PRIMARY KEY,
  object_path TEXT NOT NULL,
  file_name TEXT NOT NULL,
  content_type TEXT NOT NULL DEFAULT 'application/pdf',
  size INTEGER NOT NULL DEFAULT 0,
  uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (patent_id) REFERENCES patents(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS reading_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  publication_number TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS reading_documents (
  patent_id INTEGER PRIMARY KEY REFERENCES reading_items(id) ON DELETE CASCADE,
  object_path TEXT NOT NULL,
  file_name TEXT NOT NULL,
  content_type TEXT NOT NULL DEFAULT 'application/pdf',
  size INTEGER NOT NULL DEFAULT 0,
  uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS family_profiles (
  number TEXT PRIMARY KEY, name TEXT NOT NULL, filed TEXT NOT NULL, inventors TEXT NOT NULL, tags TEXT NOT NULL,
  archive_only INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS family_file_keys (
  number TEXT PRIMARY KEY, storage_key TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS word_label_boxes (
  scope TEXT NOT NULL,
  record_id INTEGER NOT NULL,
  path TEXT NOT NULL,
  image_version TEXT NOT NULL,
  key TEXT NOT NULL,
  x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,
  PRIMARY KEY (scope, record_id, path, image_version, key)
);
CREATE TABLE IF NOT EXISTS fees (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  patent_id INTEGER NOT NULL,
  fee_type TEXT NOT NULL DEFAULT '年费',
  fee_region TEXT NOT NULL DEFAULT '',
  due_date TEXT NOT NULL,
  amount REAL,
  raw_value TEXT NOT NULL DEFAULT '',
  currency TEXT NOT NULL DEFAULT 'CNY',
  status TEXT NOT NULL DEFAULT '待缴费',
  paid_date TEXT,
  note TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'manual',
  source_key TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (patent_id) REFERENCES patents(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_fees_due_status ON fees(due_date,status);
CREATE INDEX IF NOT EXISTS idx_fees_patent ON fees(patent_id);
"""



SELECT_SQL = """SELECT p.id, p.application_number AS applicationNumber, p.title,
p.country_region AS countryRegion, p.patent_type AS patentType, p.application_date AS applicationDate,
p.publication_date AS publicationDate, p.publication_number AS publicationNumber, p.grant_date AS grantDate,
p.expiration_date AS expirationDate,
p.legal_status AS legalStatus, p.department, p.product_line AS productLine,
p.family_number AS familyNumber, p.family_name AS familyName,
p.inventors, p.owner, p.agent_reference AS agentReference, p.claim_count AS claimCount,
p.independent_claim_count AS independentClaimCount, p.page_count AS pageCount,
p.cn_draft_status AS cnDraftStatus, p.foreign_draft_status AS foreignDraftStatus,
p.related_numbers AS relatedNumbers, p.case_notes AS caseNotes, p.tags, p.source
FROM patents p"""



def connect() -> sqlite3.Connection:
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn



def family_members(conn, number=None):
    return [dict(row) for row in conn.execute("""
        SELECT * FROM (SELECT id,'ledger' scope,coalesce(nullif(family_number,''),application_number) family,
               family_name familyName,title,application_number number,publication_number publication,
               application_date filed,inventors,legal_status status,tags,country_region region FROM patents
        UNION ALL SELECT id,'library',coalesce(nullif(family_number,''),'未归档文献'),'未归档文献',
               title,publication_number,publication_number,'','','',tags,'' FROM reading_items)
        WHERE (? IS NULL OR family=?) ORDER BY filed,number""", (number, number))]


def family_catalog(conn):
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
        for key in ('number', 'name', 'filed', 'inventors', 'tags'):
            if row['archive_only']:
                family[key] = family.get(key) or row[key]
            else:
                family[key] = row[key] or family.get(key, '')
    return sorted(families.values(),key=lambda f:(f['filed'],f['number']),reverse=True)


def family_exists(conn, number):
    return bool(conn.execute('SELECT 1 FROM family_profiles WHERE number=?', (number,)).fetchone()
                or family_members(conn, number))


def initialize_database() -> None:
    from patent_dashboard.families import preserve_family_archive

    with closing(connect()) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        columns = {row[1] for row in conn.execute("PRAGMA table_info(patents)")}
        if "family_number" not in columns:
            conn.execute("ALTER TABLE patents ADD COLUMN family_number TEXT")
        if "family_name" not in columns:
            conn.execute("ALTER TABLE patents ADD COLUMN family_name TEXT")
        if "inventors" not in columns:
            conn.execute("ALTER TABLE patents ADD COLUMN inventors TEXT NOT NULL DEFAULT ''")
        migrations = {
            "country_region": "TEXT NOT NULL DEFAULT '中国'",
            "publication_date": "TEXT",
            "expiration_date": "TEXT",
            "agent_reference": "TEXT NOT NULL DEFAULT ''",
            "claim_count": "INTEGER",
            "independent_claim_count": "INTEGER",
            "page_count": "INTEGER",
            "cn_draft_status": "TEXT NOT NULL DEFAULT ''",
            "foreign_draft_status": "TEXT NOT NULL DEFAULT ''",
            "related_numbers": "TEXT NOT NULL DEFAULT ''",
            "case_notes": "TEXT NOT NULL DEFAULT ''",
        }
        for name, definition in migrations.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE patents ADD COLUMN {name} {definition}")
        if "application_key" not in columns:
            conn.execute("ALTER TABLE patents ADD COLUMN application_key TEXT NOT NULL DEFAULT ''")
        for row in conn.execute("SELECT id,application_number FROM patents WHERE application_key=''").fetchall():
            conn.execute("UPDATE patents SET application_key=? WHERE id=?", (number_key(row[1]), row[0]))
        conn.execute("CREATE INDEX IF NOT EXISTS idx_patents_application_key ON patents(application_key)")
        for table in ('patents', 'reading_items'):
            columns = {row[1] for row in conn.execute(f'PRAGMA table_info({table})')}
            for field in ('folder_name', 'legacy_folder', 'tags'):
                if field not in columns:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
        for table in ('patents', 'reading_items'):
            columns = {row[1] for row in conn.execute(f'PRAGMA table_info({table})')}
            for field in ('main_draft', 'prior_draft', *(['family_number'] if table == 'reading_items' else [])):
                if field not in columns:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
        for table in ('patents', 'reading_items'):
            conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_folder ON {table}(folder_name COLLATE NOCASE)")
        family_columns = {row[1] for row in conn.execute("PRAGMA table_info(family_profiles)")}
        if "archive_only" not in family_columns:
            conn.execute("ALTER TABLE family_profiles ADD COLUMN archive_only INTEGER NOT NULL DEFAULT 0")
        fee_columns = {row[1] for row in conn.execute("PRAGMA table_info(fees)")}
        fee_migrations = {
            "fee_region": "TEXT NOT NULL DEFAULT ''",
            "raw_value": "TEXT NOT NULL DEFAULT ''",
            "source": "TEXT NOT NULL DEFAULT 'manual'",
            "source_key": "TEXT",
        }
        for name, definition in fee_migrations.items():
            if name not in fee_columns:
                conn.execute(f"ALTER TABLE fees ADD COLUMN {name} {definition}")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_fees_source_key ON fees(source_key)")
        if "record_key" not in fee_columns:
            conn.execute("ALTER TABLE fees ADD COLUMN record_key TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_fees_record_key ON fees(record_key)")
        conn.execute("UPDATE fees SET record_key=lower(hex(randomblob(16))) WHERE record_key IS NULL")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS assign_fee_record_key
            AFTER INSERT ON fees WHEN NEW.record_key IS NULL BEGIN
                UPDATE fees SET record_key=lower(hex(randomblob(16))) WHERE id=NEW.id;
            END""")
        conn.execute("""UPDATE patents SET country_region=CASE
            WHEN UPPER(REPLACE(application_number,' ','')) LIKE 'EP%' THEN '欧洲'
            WHEN UPPER(REPLACE(application_number,' ','')) LIKE 'IN%' THEN '印度'
            WHEN UPPER(REPLACE(application_number,' ','')) LIKE 'PCT%' OR UPPER(REPLACE(application_number,' ','')) LIKE 'WO%' THEN 'PCT'
            WHEN UPPER(REPLACE(application_number,' ','')) LIKE 'US%' OR application_number LIKE '%/%' THEN '美国'
            ELSE '中国' END
            WHERE country_region IS NULL OR TRIM(country_region)='' OR
            (country_region='中国' AND (UPPER(REPLACE(application_number,' ','')) LIKE 'US%' OR
             UPPER(REPLACE(application_number,' ','')) LIKE 'EP%' OR UPPER(REPLACE(application_number,' ','')) LIKE 'IN%' OR
             UPPER(REPLACE(application_number,' ','')) LIKE 'PCT%' OR UPPER(REPLACE(application_number,' ','')) LIKE 'WO%' OR application_number LIKE '%/%'))""")
        conn.execute("UPDATE patents SET family_number=application_number WHERE family_number IS NULL OR TRIM(family_number)='' ")
        conn.execute("UPDATE patents SET family_name=title WHERE family_name IS NULL OR TRIM(family_name)='' ")

        if (settings.DATA_DIR / 'families').is_dir():
            for number in dict.fromkeys(member['family'] for member in family_members(conn)):
                preserve_family_archive(conn, number)



def matching_patents(conn, number):
    return conn.execute(SELECT_SQL + " WHERE p.application_key=? ORDER BY p.id", (number_key(number),)).fetchall()


def duplicate_applications(conn):
    rows = conn.execute("""SELECT id,application_number AS number,title,application_key AS key,
        coalesce(nullif(family_number,''),application_number) AS family
        FROM patents WHERE application_key IN (
            SELECT application_key FROM patents GROUP BY application_key HAVING count(*) > 1
        ) ORDER BY application_key,id""")
    groups = {}
    for row in rows:
        groups.setdefault(row["key"], []).append(dict(row))
    return list(groups.values())


def upsert_patent(conn: sqlite3.Connection, payload: dict, source="manual", *, create_only=False) -> int:
    row = normalized_patent(payload)
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    matches = matching_patents(conn, row["applicationNumber"])
    if len(matches) > 1:
        raise ValueError("本地有多件专利使用同一申请号，请先在首页核对。")
    if matches:
        if create_only:
            raise ValueError("该申请号已存在，请打开已有专利。")
        row["applicationNumber"] = matches[0]["applicationNumber"]
    conn.execute(
        """INSERT INTO patents
        (application_number,application_key,title,country_region,patent_type,application_date,publication_date,publication_number,grant_date,expiration_date,
         legal_status,department,product_line,family_number,family_name,inventors,owner,agent_reference,claim_count,
         independent_claim_count,page_count,cn_draft_status,foreign_draft_status,related_numbers,case_notes,source)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(application_number) DO UPDATE SET
          title=excluded.title, country_region=excluded.country_region, patent_type=excluded.patent_type,
          application_date=excluded.application_date, publication_date=excluded.publication_date,
          publication_number=excluded.publication_number, grant_date=excluded.grant_date,
          expiration_date=excluded.expiration_date, legal_status=excluded.legal_status,
          department=excluded.department, product_line=excluded.product_line,
          family_number=excluded.family_number, family_name=excluded.family_name, inventors=excluded.inventors,
          owner=excluded.owner, agent_reference=excluded.agent_reference, claim_count=excluded.claim_count,
          independent_claim_count=excluded.independent_claim_count, page_count=excluded.page_count,
          cn_draft_status=excluded.cn_draft_status, foreign_draft_status=excluded.foreign_draft_status,
          related_numbers=excluded.related_numbers, case_notes=excluded.case_notes,
          source=excluded.source, updated_at=CURRENT_TIMESTAMP""",
        (row["applicationNumber"], number_key(row["applicationNumber"]), row["title"], row["countryRegion"], row["patentType"], row["applicationDate"],
         row["publicationDate"] or None, row["publicationNumber"] or None,
         row["grantDate"] or None, row["expirationDate"] or None, row["legalStatus"],
         row["department"], row["productLine"], row["familyNumber"] or None,
         row["familyName"] or None, row["inventors"], row["owner"], row["agentReference"],
         row["claimCount"], row["independentClaimCount"], row["pageCount"], row["cnDraftStatus"],
         row["foreignDraftStatus"], row["relatedNumbers"], row["caseNotes"], source),
    )
    return int(conn.execute("SELECT id FROM patents WHERE application_number=?", (row["applicationNumber"],)).fetchone()[0])



FEE_FIELDS = (
    ("fee_type", "feeType", "其他"), ("fee_region", "feeRegion", ""), ("due_date", "dueDate", ""),
    ("amount", "amount", None), ("raw_value", "rawValue", ""), ("currency", "currency", "CNY"),
    ("status", "status", "费用记录"), ("paid_date", "paidDate", None), ("note", "note", ""),
)


def fee_values(payload):
    return tuple(payload.get(key, default) if key == "amount" else clean_text(payload.get(key), default or "") or default
                 for _, key, default in FEE_FIELDS)


def save_imported_fee(conn, patent_id, values, *, fee_id=None, record_key=None, source_key=None):
    if fee_id is None:
        conn.execute("""INSERT INTO fees(patent_id,fee_type,fee_region,due_date,amount,raw_value,currency,status,
            paid_date,note,source,record_key,source_key) VALUES(?,?,?,?,?,?,?,?,?,?,'excel',?,?)""",
            (patent_id, *values, record_key, source_key))
    else:
        conn.execute("""UPDATE fees SET fee_type=?,fee_region=?,due_date=?,amount=?,raw_value=?,currency=?,
            status=?,paid_date=?,note=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND source='excel'""",
            (*values, fee_id))

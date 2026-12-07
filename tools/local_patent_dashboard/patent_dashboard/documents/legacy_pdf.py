"""Locate and preserve PDFs attached by older versions of the local dashboard."""
from __future__ import annotations

import json
import re
import shutil
from contextlib import closing

import patent_dashboard.config as settings
import patent_dashboard.documents.storage as storage
from patent_dashboard.database import connect


def publication_hint(path):
    if path.parent.parent != storage.documents_dir() and not path.parents[2].name.startswith(("文献-", "台账-")):
        return ""
    try:
        analysis = json.loads(path.with_name("analysis.json").read_text(encoding="utf-8"))
        return str(analysis.get("metadata", {}).get("publicationNumber") or "")
    except (FileNotFoundError, ValueError, AttributeError):
        return ""


def inspect_document(patent_id, library=False):
    with storage.FILE_LOCK, closing(connect()) as conn, conn:
        table = "reading_documents" if library else "patent_documents"
        row = conn.execute(f"SELECT * FROM {table} WHERE patent_id=?", (patent_id,)).fetchone()
        previous = managed_path(row["object_path"]) if row else None
        hint = publication_hint(previous) if previous else ""
        root = storage.folder_for(conn, patent_id, library, hint)
        members = "reading_items" if library else "patents"
        member = conn.execute(f"SELECT title,legacy_folder FROM {members} WHERE id=?", (patent_id,)).fetchone()
        old_pdf = previous and previous.parent.parent == storage.documents_dir() and re.fullmatch(r"[0-9a-f]{32}", previous.parent.name)
        shared_pdf = (previous and member["legacy_folder"] and root not in previous.parents
                      and storage.child(storage.documents_dir(), member["legacy_folder"]) in previous.parents)
        if previous and previous.is_file() and (old_pdf or shared_pdf):
            directory = storage.revision_dir(root)
            try:
                shutil.copy2(previous, directory / "original.pdf")
                analysis = previous.with_name("analysis.json")
                if analysis.is_file():
                    shutil.copy2(analysis, directory / analysis.name)
                conn.execute(f"UPDATE {table} SET object_path=? WHERE patent_id=?",
                             ((directory / "original.pdf").relative_to(settings.DATA_DIR.resolve()).as_posix(), patent_id))
                conn.commit()
            except Exception:
                shutil.rmtree(directory)
                raise
            if not shared_pdf:
                remove_managed_document(row["object_path"])
        row = conn.execute(f"SELECT * FROM {table} WHERE patent_id=?", (patent_id,)).fetchone()
        return root, member["title"], dict(row) if row else None


def managed_path(relative):
    base = settings.DATA_DIR.resolve()
    path = (base / relative).resolve()
    if base not in path.parents:
        raise ValueError("文件路径不正确。")
    return path


def remove_managed_document(relative):
    with storage.FILE_LOCK:
        path = managed_path(relative)
        base = storage.documents_dir()
        legacy = path.parent.parent == base and re.fullmatch(r"[0-9a-f]{32}", path.parent.name)
        version = len(path.parents) >= 4 and path.parents[3] == base and path.parents[1].name == "_原文" and path.parent.name.isdigit()
        if path.name == "original.pdf" and (legacy or version):
            with closing(connect()) as conn:
                for table in ("patent_documents", "reading_documents"):
                    if conn.execute(f"SELECT 1 FROM {table} WHERE object_path=?", (relative,)).fetchone():
                        return
            for name in ("original.pdf", "analysis.json", "analysis.tmp"):
                path.with_name(name).unlink(missing_ok=True)
            storage.prune(path.parent)


def delete_document(patent_id, library=False):
    with storage.FILE_LOCK:
        _, _, row = inspect_document(patent_id, library)
        with closing(connect()) as conn, conn:
            table = "reading_documents" if library else "patent_documents"
            conn.execute(f"DELETE FROM {table} WHERE patent_id=?", (patent_id,))
        if row:
            remove_managed_document(row["object_path"])
        return {"deleted": bool(row)}

"""Baut library.db und covers/ aus dem Cache der reMarkable-Desktop-App.

Nur PDFs und EPUBs (keine Notizbuecher, kein Papierkorb).
Erneut ausfuehren aktualisiert den Index; vorhandene Cover werden wiederverwendet.
"""
import json
import os
import sqlite3
import sys

import pymupdf as fitz

from config import CACHE, COVERS, DB, ROOT_FOLDER  # ROOT_FOLDER: nur dieser Ordner (inkl. Unterordner); "" = alles

SNIPPET_CHARS = 1500


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def load_metadata():
    items = {}
    for entry in os.scandir(CACHE):
        if entry.name.endswith(".metadata"):
            meta = read_json(entry.path)
            if meta and not meta.get("deleted"):
                items[entry.name[: -len(".metadata")]] = meta
    return items


def folder_path(uid, items):
    parts = []
    parent = items[uid].get("parent") or ""
    while parent and parent in items:
        parts.append(items[parent].get("visibleName", ""))
        parent = items[parent].get("parent") or ""
    if parent == "trash":
        return None
    return "/".join(reversed(parts))


def clean_authors(doc_meta):
    authors = [a.strip() for a in (doc_meta.get("authors") or []) if a and a.strip()]
    return ", ".join(a for a in authors if a.lower() not in ("null", "unknown", "admin", "user"))


def extract(path, cover_path):
    """Liefert (Textanfang, Seitenzahl) und schreibt das Cover, falls noch nicht vorhanden."""
    doc = fitz.open(path)
    try:
        text = ""
        for page in doc:
            text += page.get_text() + "\n"
            if len(text) >= SNIPPET_CHARS:
                break
        if not os.path.exists(cover_path) and doc.page_count:
            page = doc[0]
            zoom = 300 / max(page.rect.width, 1)
            page.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).save(cover_path, jpg_quality=80)
        return " ".join(text.split())[:SNIPPET_CHARS], doc.page_count
    finally:
        doc.close()


def file_sig(path):
    st = os.stat(path)
    return f"{st.st_size}-{int(st.st_mtime)}"


def update(force=False, verbose=False):
    """Gleicht den Index mit dem Cache ab.

    Nur neue oder geaenderte Dateien werden geoeffnet (Cover + Textanfang).
    Gibt (neu, geaendert, entfernt) als Listen von IDs zurueck; "geaendert" heisst
    Datei oder Name anders, also Embedding neu berechnen.
    """
    if not os.path.isdir(CACHE):
        raise RuntimeError(f"reMarkable-Cache nicht gefunden: {CACHE} "
                           "(Desktop-App installiert? Sonst remarkable_cache in config.toml setzen)")
    os.makedirs(COVERS, exist_ok=True)
    items = load_metadata()
    con = sqlite3.connect(DB)
    con.execute(
        """CREATE TABLE IF NOT EXISTS books (
            id TEXT PRIMARY KEY, name TEXT, title TEXT, authors TEXT,
            file_type TEXT, folder TEXT, pages INTEGER, last_opened INTEGER,
            has_cover INTEGER, snippet TEXT, cluster INTEGER)"""
    )
    if "file_sig" not in [r[1] for r in con.execute("PRAGMA table_info(books)")]:
        con.execute("ALTER TABLE books ADD COLUMN file_sig TEXT")
    known = {r[0]: (r[1], r[2]) for r in con.execute("SELECT id, name, file_sig FROM books")}
    seen, added, changed = set(), [], []
    docs = [u for u, m in items.items() if m.get("type") == "DocumentType"]
    for i, uid in enumerate(docs, 1):
        content = read_json(os.path.join(CACHE, uid + ".content")) or {}
        ftype = content.get("fileType")
        if ftype not in ("pdf", "epub"):
            continue
        folder = folder_path(uid, items)
        if folder is None:
            continue
        if ROOT_FOLDER and folder != ROOT_FOLDER and not folder.startswith(ROOT_FOLDER + "/"):
            continue
        src = os.path.join(CACHE, f"{uid}.{ftype}")
        if not os.path.exists(src):
            continue
        meta = items[uid]
        doc_meta = content.get("documentMetadata") or {}
        name = meta.get("visibleName", "")
        sig = file_sig(src)
        seen.add(uid)
        if not force and uid in known and known[uid][1] in (sig, None):
            # None: Eintrag von vor der Signatur-Spalte, Signatur einfach nachtragen
            # Datei unveraendert: nur Metadaten (Name, Ordner, zuletzt geoeffnet) nachziehen
            con.execute("UPDATE books SET name=?, folder=?, last_opened=?, file_sig=? WHERE id=?",
                        (name, folder, int(meta.get("lastOpened") or 0), sig, uid))
            if known[uid][0] != name:
                changed.append(uid)
            continue
        cover = os.path.join(COVERS, uid + ".jpg")
        if uid in known and os.path.exists(cover):
            os.remove(cover)  # Datei hat sich geaendert, Cover neu rendern
        try:
            snippet, pages = extract(src, cover)
        except Exception as e:  # kaputte Dateien nicht den ganzen Lauf abbrechen lassen
            print(f"  ! {name}: {e}", file=sys.stderr)
            snippet, pages = "", content.get("pageCount") or 0
        con.execute(
            """INSERT INTO books (id, name, title, authors, file_type, folder, pages,
                   last_opened, has_cover, snippet, file_sig)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET name=excluded.name, title=excluded.title,
                   authors=excluded.authors, folder=excluded.folder, pages=excluded.pages,
                   last_opened=excluded.last_opened, has_cover=excluded.has_cover,
                   snippet=excluded.snippet, file_sig=excluded.file_sig""",
            (
                uid,
                name,
                (doc_meta.get("title") or "").strip(),
                clean_authors(doc_meta),
                ftype,
                folder,
                pages,
                int(meta.get("lastOpened") or 0),
                int(os.path.exists(cover)),
                snippet,
                sig,
            ),
        )
        (changed if uid in known else added).append(uid)
        if verbose and i % 100 == 0:
            con.commit()
            print(f"{i}/{len(docs)}", flush=True)
    # Buecher, die nicht mehr im Ordner sind, entfernen
    removed = [u for u in known if u not in seen]
    con.executemany("DELETE FROM books WHERE id=?", [(u,) for u in removed])
    con.commit()
    con.close()
    return added, changed, removed


def main():
    added, changed, removed = update(force="--force" in sys.argv, verbose=True)
    print(f"{len(added)} neu, {len(changed)} geaendert, {len(removed)} entfernt")


if __name__ == "__main__":
    main()

"""Full-text passage index for retrieval (RAG): every book split into short passages.

Hybrid search over the whole library:
  - semantic: a fast static embedding model (default potion-multilingual-128M) per passage
  - keyword:  SQLite FTS5 (BM25)
Both rankings are merged with reciprocal rank fusion. Results carry book and page,
so answers can cite them.

Built incrementally: only new or changed books are processed, so the first run takes
a few minutes and later runs seconds. Stored in passages.db next to library.db.

    python passages.py              # build / update the index
    python passages.py "query"      # try a search
"""
import os
import re
import sqlite3
import sys
import threading
import time
import unicodedata

import numpy as np
import pymupdf

from config import CACHE, DB, PASSAGE_MODEL, PASSAGES_DB

CHUNK_CHARS = 800      # passage length; long enough for context, short enough to stay specific
OVERLAP = 120          # passages overlap so a thought cut at a boundary is still found
MIN_CHARS = 80         # skip near-empty pages (title pages, images)
RRF_K = 60
CANDIDATES = 200

_model = None
_model_lock = threading.Lock()
_cache = {"key": None}


def model():
    global _model
    with _model_lock:
        if _model is None:
            from fastembed import TextEmbedding
            _model = TextEmbedding(PASSAGE_MODEL)
    return _model


def connect():
    con = sqlite3.connect(PASSAGES_DB, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript("""
        CREATE TABLE IF NOT EXISTS passage_books (
            book_id TEXT PRIMARY KEY, file_sig TEXT, model TEXT, n INTEGER, emb BLOB, updated REAL);
        CREATE TABLE IF NOT EXISTS passages (
            id INTEGER PRIMARY KEY, book_id TEXT, chunk INTEGER, page INTEGER, text TEXT);
        CREATE INDEX IF NOT EXISTS passages_book ON passages (book_id, chunk);
        CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(
            text, content='passages', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
        CREATE VIRTUAL TABLE IF NOT EXISTS passages_vocab USING fts5vocab(passages_fts, 'row');
    """)
    return con


# ------------------------------------------------------------------ chunking

def split_page(text):
    """Splits one page into overlapping passages, preferring sentence ends as boundaries."""
    text = " ".join(text.split())
    if len(text) < MIN_CHARS:
        return []
    out, start = [], 0
    while start < len(text):
        end = min(start + CHUNK_CHARS, len(text))
        if end < len(text):
            cut = max(text.rfind(". ", start + CHUNK_CHARS // 2, end), text.rfind("? ", start + CHUNK_CHARS // 2, end),
                      text.rfind("! ", start + CHUNK_CHARS // 2, end))
            if cut > 0:
                end = cut + 1
        piece = text[start:end].strip()
        if len(piece) >= MIN_CHARS or not out:
            out.append(piece)
        if end >= len(text):
            break
        start = max(end - OVERLAP, start + 1)
        # do not start in the middle of a word
        space = text.find(" ", start)
        if 0 <= space < end:
            start = space + 1
    return out


def book_passages(path):
    """[(page, text)] for a PDF/EPUB, pages counted from 1."""
    doc = pymupdf.open(path)
    try:
        return [(n, piece) for n, page in enumerate(doc, 1) for piece in split_page(page.get_text())]
    finally:
        doc.close()


# ------------------------------------------------------------------ indexing

def sync(verbose=False):
    """Brings passages.db in line with library.db. Returns (books indexed, books removed)."""
    lib = sqlite3.connect(DB)
    books = {r[0]: r[1:] for r in lib.execute("SELECT id, file_type, file_sig, name FROM books")}
    lib.close()
    con = connect()
    known = {r[0]: (r[1], r[2]) for r in con.execute("SELECT book_id, file_sig, model FROM passage_books")}
    removed = [b for b in known if b not in books]
    todo = [b for b, (_, sig, _) in books.items() if known.get(b) != (sig, PASSAGE_MODEL)]
    for b in removed:
        _delete(con, b)
    con.commit()
    t0, n_total = time.time(), 0
    for i, book_id in enumerate(todo, 1):
        ftype, sig, name = books[book_id]
        try:
            items = book_passages(os.path.join(CACHE, f"{book_id}.{ftype}"))
        except Exception as e:  # broken file: index it as empty so it is not retried every time
            print(f"  ! {name}: {e}", file=sys.stderr)
            items = []
        emb = np.zeros((0, 0), dtype=np.float16)
        if items:
            vecs = np.array(list(model().embed([t for _, t in items], batch_size=256)), dtype=np.float32)
            vecs /= np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-9)
            emb = vecs.astype(np.float16)
        _delete(con, book_id)
        for chunk, (page, text) in enumerate(items):
            cur = con.execute("INSERT INTO passages (book_id, chunk, page, text) VALUES (?, ?, ?, ?)",
                              (book_id, chunk, page, text))
            con.execute("INSERT INTO passages_fts (rowid, text) VALUES (?, ?)", (cur.lastrowid, text))
        con.execute("INSERT INTO passage_books (book_id, file_sig, model, n, emb, updated) VALUES (?, ?, ?, ?, ?, ?)",
                    (book_id, sig, PASSAGE_MODEL, len(items), emb.tobytes(), time.time()))
        con.commit()  # per book, so an interrupted first run resumes where it stopped
        n_total += len(items)
        if verbose:
            print(f"{i}/{len(todo)}  {len(items):5d} passages  {name[:70]}", flush=True)
    if verbose and todo:
        print(f"{n_total} passages from {len(todo)} books in {time.time() - t0:.0f} s")
    con.close()
    return len(todo), len(removed)


def _delete(con, book_id):
    for (pid, text) in con.execute("SELECT id, text FROM passages WHERE book_id=?", (book_id,)).fetchall():
        con.execute("INSERT INTO passages_fts (passages_fts, rowid, text) VALUES ('delete', ?, ?)", (pid, text))
    con.execute("DELETE FROM passages WHERE book_id=?", (book_id,))
    con.execute("DELETE FROM passage_books WHERE book_id=?", (book_id,))


# ------------------------------------------------------------------ search

def available():
    if not os.path.exists(PASSAGES_DB):
        return False
    con = connect()
    try:
        return con.execute("SELECT COUNT(*) FROM passage_books").fetchone()[0] > 0
    finally:
        con.close()


def _vectors(con):
    """All passage vectors in one matrix plus their passage ids (cached until the index changes)."""
    key = con.execute("SELECT COUNT(*), TOTAL(n), MAX(updated) FROM passage_books").fetchone()
    if _cache["key"] != key:
        mats, ids = [], []
        for book_id, n, blob in con.execute("SELECT book_id, n, emb FROM passage_books WHERE n > 0 ORDER BY book_id"):
            mats.append(np.frombuffer(blob, dtype=np.float16).reshape(n, -1))
            ids.append(np.array([r[0] for r in con.execute(
                "SELECT id FROM passages WHERE book_id=? ORDER BY chunk", (book_id,))], dtype=np.int64))
        # stored as float16, held as float32: numpy multiplies float16 very slowly
        _cache.update(key=key, emb=np.vstack(mats).astype(np.float32) if mats else np.zeros((0, 1), np.float32),
                      ids=np.concatenate(ids) if ids else np.zeros(0, np.int64))
    return _cache["emb"], _cache["ids"]


def _fts_query(con, query):
    """OR query over the words of the question, without words found in >10 % of passages ("und", "the")."""
    words = list(dict.fromkeys(w.lower() for w in re.findall(r"\w+", query, flags=re.UNICODE) if len(w) > 1))
    if not words:
        return ""
    total = con.execute("SELECT COUNT(*) FROM passages").fetchone()[0] or 1
    df = dict(con.execute(f"SELECT term, doc FROM passages_vocab WHERE term IN ({','.join('?' * len(words))})",
                          [unicodedata.normalize("NFKD", w).encode("ascii", "ignore").decode() or w for w in words]))
    def common(w):
        return df.get(unicodedata.normalize("NFKD", w).encode("ascii", "ignore").decode() or w, 0) > total * 0.10
    keep = [w for w in words if not common(w)] or words
    return " OR ".join(f'"{w}"' for w in keep)


def search(query, limit=10, book_ids=None):
    """Hybrid search. Returns [{id, book_id, page, text, score}], best first."""
    con = connect()
    try:
        allowed = None
        if book_ids:
            allowed = {r[0] for r in con.execute(
                f"SELECT id FROM passages WHERE book_id IN ({','.join('?' * len(book_ids))})", list(book_ids))}
        fused = {}
        # semantic ranking
        emb, ids = _vectors(con)
        if len(ids):
            qv = np.array(next(iter(model().embed([query]))), dtype=np.float32)
            qv /= max(np.linalg.norm(qv), 1e-9)
            scores = emb @ qv
            if allowed is not None:
                mask = np.isin(ids, np.fromiter(allowed, np.int64))
                scores = np.where(mask, scores, -np.inf)
            top = np.argpartition(-scores, min(CANDIDATES, len(scores) - 1))[:CANDIDATES]
            top = top[np.argsort(-scores[top])]
            for rank, i in enumerate(t for t in top if np.isfinite(scores[t])):
                fused[int(ids[i])] = fused.get(int(ids[i]), 0) + 1 / (RRF_K + rank)
        # keyword ranking (BM25)
        fq = _fts_query(con, query)
        if fq:
            rows = con.execute("SELECT rowid FROM passages_fts WHERE passages_fts MATCH ? ORDER BY rank LIMIT ?",
                               (fq, CANDIDATES if allowed is None else CANDIDATES * 20)).fetchall()
            rows = [r[0] for r in rows if allowed is None or r[0] in allowed][:CANDIDATES]
            for rank, pid in enumerate(rows):
                fused[pid] = fused.get(pid, 0) + 1 / (RRF_K + rank)
        out, seen = [], set()
        for pid, score in sorted(fused.items(), key=lambda x: -x[1]):
            book_id, page, text = con.execute("SELECT book_id, page, text FROM passages WHERE id=?", (pid,)).fetchone()
            if (book_id, page) in seen:  # one hit per page is enough
                continue
            seen.add((book_id, page))
            out.append({"id": pid, "book_id": book_id, "page": page, "text": text, "score": round(score, 4)})
            if len(out) >= limit:
                break
        return out
    finally:
        con.close()


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) > 1:
        lib = sqlite3.connect(DB)
        names = dict(lib.execute("SELECT id, name FROM books"))
        for r in search(" ".join(sys.argv[1:]), limit=8):
            print(f"[{r['score']}] {names.get(r['book_id'], r['book_id'])[:60]}, p. {r['page']}\n    {r['text'][:220]}\n")
        return
    indexed, removed = sync(verbose=True)
    print(f"{indexed} books indexed, {removed} removed -> {PASSAGES_DB}")


if __name__ == "__main__":
    main()

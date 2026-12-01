"""MCP-Server fuer die reMarkable-Bibliothek (stdio).

Gibt Claude Zugriff auf Themen, Titelsuche und den Text der Buecher.
Registrieren:  claude mcp add --scope user remarkable-library -- <venv-python> <pfad>/mcp_server.py
"""
import os
import re

import numpy as np
import pymupdf
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from app import CACHE, all_books, embed_model, embeddings, library

MAX_READ_PAGES = 30
MAX_READ_CHARS = 60000
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

mcp = MCPServer(
    name="remarkable-library",
    instructions=(
        "Access to the user's personal book library from their reMarkable tablet (PDFs and EPUBs). "
        "Call list_topics for an overview of the topics. For questions about content, start with "
        "search_passages: it searches the full text of all books by meaning and keywords and returns "
        "passages with book and page. Then read_book around promising pages for context. "
        "find_books or list_books find documents by title, author or topic; get_book shows the table of "
        "contents; search_in_book finds an exact word in one book. Cite book and page number in answers."
    ),
)


def _books_by_id():
    books, _, group_of = all_books()
    for b in books:
        b["group"] = group_of.get(b["topic"], "Unsortiert")
    return {b["id"]: b for b in books}


def _summary(b):
    return {k: b[k] for k in ("id", "name", "authors", "group", "topic", "folder", "pages", "type")}


def _open(book_id):
    b = _books_by_id().get(book_id)
    if not b:
        raise ValueError(f"Unbekannte Buch-ID: {book_id}")
    return b, pymupdf.open(os.path.join(CACHE, f"{book_id}.{b['type']}"))


@mcp.tool(annotations=READ_ONLY)
def search_passages(query: str, limit: int = 10, book_id: str | None = None,
                    topic: str | None = None) -> list[dict]:
    """Durchsucht den Volltext ALLER Buecher nach passenden Textstellen (semantisch + Stichworte).

    Fuer inhaltliche Fragen der beste Einstieg. Liefert Abschnitte (~800 Zeichen) mit Buch und Seite,
    beste zuerst. Optional auf ein Buch (book_id) oder ein Thema beschraenken. Formuliere die Anfrage
    so, wie die Stelle im Buch klingen koennte, ggf. in der Sprache des Buchs; bei Bedarf mehrmals
    mit anderen Worten suchen.
    """
    import passages
    if not passages.available():
        raise ValueError("Volltext-Index fehlt - 'python passages.py' ausfuehren. Bis dahin find_books/search_in_book nutzen.")
    books = _books_by_id()
    ids = [book_id] if book_id else ([i for i, b in books.items() if b["topic"] == topic] if topic else None)
    out = []
    for hit in passages.search(query, limit=min(limit, 30), book_ids=ids):
        b = books.get(hit["book_id"])
        if b:
            out.append({"book_id": b["id"], "name": b["name"], "authors": b["authors"],
                        "page": hit["page"], "text": hit["text"]})
    return out


@mcp.tool(annotations=READ_ONLY)
def list_topics() -> list[dict]:
    """Alle Themengruppen und Themen der Bibliothek mit Anzahl der Dokumente."""
    return library()["groups"]


@mcp.tool(annotations=READ_ONLY)
def list_books(topic: str | None = None, group: str | None = None, folder: str | None = None,
               limit: int = 200) -> list[dict]:
    """Listet Dokumente, optional gefiltert nach Thema, Themengruppe oder reMarkable-Ordner (Praefix, z. B. 'Library/Fiction')."""
    out = []
    for b in sorted(_books_by_id().values(), key=lambda b: b["name"].lower()):
        if topic and b["topic"] != topic:
            continue
        if group and b["group"] != group:
            continue
        if folder and not (b["folder"] or "").startswith(folder):
            continue
        out.append(_summary(b))
    return out[:limit]


@mcp.tool(annotations=READ_ONLY)
def find_books(query: str, limit: int = 20, group: str | None = None) -> list[dict]:
    """Sucht Dokumente nach Titel/Autor und inhaltlich (semantisch ueber Titel + Textanfang).

    Treffer im Titel kommen zuerst, danach die inhaltlich aehnlichsten.
    """
    books = _books_by_id()
    q = query.lower()
    exact = [i for i, b in books.items() if q in b["name"].lower() or q in (b["authors"] or "").lower()]
    emb, ids, _ = embeddings()
    qv = np.array(next(iter(embed_model().embed([query]))), dtype=np.float32)
    scores = emb @ (qv / np.linalg.norm(qv))
    semantic = [ids[i] for i in np.argsort(-scores)[: limit * 3]]
    out = []
    for i in dict.fromkeys(exact + semantic):
        b = books.get(i)
        if b and (not group or b["group"] == group):
            out.append(_summary(b))
        if len(out) >= limit:
            break
    return out


@mcp.tool(annotations=READ_ONLY)
def get_book(book_id: str) -> dict:
    """Details zu einem Dokument: Metadaten, Inhaltsverzeichnis (falls vorhanden) und Textanfang."""
    b, doc = _open(book_id)
    try:
        toc = [{"level": l, "title": t, "page": p} for l, t, p in doc.get_toc()[:150]]
        start = " ".join(doc[0].get_text().split())[:1500] if doc.page_count else ""
    finally:
        doc.close()
    return {**_summary(b), "toc": toc, "first_page_text": start}


@mcp.tool(annotations=READ_ONLY)
def read_book(book_id: str, start_page: int = 1, num_pages: int = 5) -> dict:
    """Liest den Text von Seiten eines Dokuments (Seiten ab 1 gezaehlt, max. 30 pro Aufruf)."""
    b, doc = _open(book_id)
    try:
        start = max(1, start_page)
        end = min(doc.page_count, start + min(num_pages, MAX_READ_PAGES) - 1)
        pages, total = [], 0
        for n in range(start, end + 1):
            text = doc[n - 1].get_text().strip()
            if total + len(text) > MAX_READ_CHARS:
                break
            pages.append({"page": n, "text": text})
            total += len(text)
        return {"id": book_id, "name": b["name"], "page_count": doc.page_count, "pages": pages}
    finally:
        doc.close()


@mcp.tool(annotations=READ_ONLY)
def search_in_book(book_id: str, query: str, max_hits: int = 20) -> dict:
    """Volltextsuche in einem Dokument (Gross/Kleinschreibung egal). Liefert Seiten mit Textausschnitt."""
    b, doc = _open(book_id)
    pattern = re.compile(re.escape(query), re.I)
    hits = []
    try:
        for n, page in enumerate(doc, 1):
            text = " ".join(page.get_text().split())
            for m in pattern.finditer(text):
                hits.append({"page": n, "context": text[max(0, m.start() - 250): m.end() + 250]})
                if len(hits) >= max_hits:
                    break
            if len(hits) >= max_hits:
                break
        return {"id": book_id, "name": b["name"], "page_count": doc.page_count, "hits": hits}
    finally:
        doc.close()


@mcp.tool(annotations=READ_ONLY)
def similar_books(book_id: str, limit: int = 10) -> list[dict]:
    """Inhaltlich aehnliche Dokumente zu einem Dokument."""
    books = _books_by_id()
    emb, ids, pos = embeddings()
    if book_id not in pos:
        raise ValueError(f"Unbekannte Buch-ID: {book_id}")
    scores = emb @ emb[pos[book_id]]
    out = [ids[i] for i in np.argsort(-scores) if ids[i] != book_id][:limit]
    return [_summary(books[i]) for i in out if i in books]


if __name__ == "__main__":
    mcp.run()

"""Lokale Web-App fuer die reMarkable-Bibliothek.

Start:  python app.py   ->  http://127.0.0.1:47821 (Port: config.toml / RM_PORT)
"""
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from functools import lru_cache

import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from config import CACHE, COVERS, DB, EMB, EMB_IDS, HOST, MODEL, PORT, TOPICS

HERE = os.path.dirname(os.path.abspath(__file__))
UNSORTED = "Unsortiert"

UPDATE = {"running": False, "result": None, "error": None, "finished": None}
_update_lock = threading.Lock()


def run_update():
    """Gleicht die Bibliothek mit dem reMarkable ab (neue/geaenderte/geloeschte Buecher)."""
    if not _update_lock.acquire(blocking=False):
        return
    UPDATE.update(running=True, error=None)
    try:
        from update import update_library
        UPDATE["result"] = update_library()
    except Exception as e:
        UPDATE["error"] = str(e)
    finally:
        UPDATE.update(running=False, finished=time.time())
        _update_lock.release()


@asynccontextmanager
async def lifespan(app):
    # Beim Start neue Buecher uebernehmen, danach das Suchmodell vorwaermen
    def startup():
        run_update()
        list(embed_model().embed(["warmup"]))
    threading.Thread(target=startup, daemon=True).start()
    yield


app = FastAPI(lifespan=lifespan)


def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE IF NOT EXISTS overrides (id TEXT PRIMARY KEY, topic TEXT)")
    return con


def load_topics():
    """topics.json: {"groups": [{"name", "topics": [{"name", "clusters": [..]}]}]}"""
    if not os.path.exists(TOPICS):
        return {"groups": []}
    with open(TOPICS, encoding="utf-8") as f:
        return json.load(f)


def topic_index(topics):
    """cluster -> (gruppe, thema) und thema -> gruppe"""
    by_cluster, group_of = {}, {}
    for g in topics["groups"]:
        for t in g["topics"]:
            group_of[t["name"]] = g["name"]
            for c in t.get("clusters", []):
                by_cluster[c] = t["name"]
    return by_cluster, group_of


def embeddings():
    # neu laden, sobald update.py die Datei geschrieben hat
    return _load_embeddings(os.path.getmtime(EMB_IDS))


@lru_cache(maxsize=1)
def _load_embeddings(mtime):
    emb = np.load(EMB)
    with open(EMB_IDS) as f:
        ids = json.load(f)
    return emb, ids, {i: n for n, i in enumerate(ids)}


@lru_cache(maxsize=1)
def embed_model():
    from fastembed import TextEmbedding
    return TextEmbedding(MODEL)


def book_dict(r, topic):
    return {
        "id": r["id"],
        "name": os.path.splitext(r["name"])[0],
        "authors": r["authors"],
        "folder": r["folder"],
        "pages": r["pages"],
        "type": r["file_type"],
        "cover": bool(r["has_cover"]),
        "topic": topic,
        "lastOpened": r["last_opened"],
    }


def all_books():
    topics = load_topics()
    by_cluster, group_of = topic_index(topics)
    con = db()
    con.execute("CREATE TABLE IF NOT EXISTS assigned (id TEXT PRIMARY KEY, topic TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS auto_assigned (id TEXT PRIMARY KEY, topic TEXT)")
    overrides = dict(con.execute("SELECT id, topic FROM overrides").fetchall())
    assigned = dict(con.execute("SELECT id, topic FROM assigned").fetchall())
    auto = dict(con.execute("SELECT id, topic FROM auto_assigned").fetchall())
    books = []
    for r in con.execute("SELECT * FROM books"):
        topic = (overrides.get(r["id"]) or assigned.get(r["id"]) or auto.get(r["id"])
                 or by_cluster.get(r["cluster"])
                 or (f"Cluster {r['cluster']}" if r["cluster"] is not None else UNSORTED))
        books.append(book_dict(r, topic))
    return books, topics, group_of


@app.get("/api/library")
def library():
    books, topics, group_of = all_books()
    counts = {}
    for b in books:
        counts[b["topic"]] = counts.get(b["topic"], 0) + 1
    groups = [
        {"name": g["name"], "topics": [{"name": t["name"], "count": counts.get(t["name"], 0)} for t in g["topics"]]}
        for g in topics["groups"]
    ]
    # Themen ohne Gruppe (unbenannte Cluster, alte Overrides) unter "Unsortiert" zeigen
    named = {t["name"] for g in topics["groups"] for t in g["topics"]}
    rest = sorted((t for t in counts if t not in named),
                  key=lambda t: (t == UNSORTED, int(t[8:]) if t.startswith("Cluster ") and t[8:].isdigit() else 0, t))
    if rest:
        groups.append({"name": UNSORTED, "topics": [{"name": t, "count": counts[t]} for t in rest]})
    for b in books:
        b["group"] = group_of.get(b["topic"], UNSORTED)
    return {"groups": groups, "books": books}


@app.get("/api/search")
def search(q: str, k: int = 60):
    """Semantische Suche ueber Titel und Textanfang."""
    emb, ids, _ = embeddings()
    qv = np.array(next(iter(embed_model().embed([q]))), dtype=np.float32)
    qv /= np.linalg.norm(qv)
    scores = emb @ qv
    top = np.argsort(-scores)[:k]
    return [{"id": ids[i], "score": float(scores[i])} for i in top]


@app.get("/api/similar/{book_id}")
def similar(book_id: str, k: int = 12):
    emb, ids, pos = embeddings()
    if book_id not in pos:
        raise HTTPException(404)
    scores = emb @ emb[pos[book_id]]
    top = [i for i in np.argsort(-scores)[: k + 1] if ids[i] != book_id][:k]
    return [ids[i] for i in top]


class TopicChange(BaseModel):
    topic: str


@app.post("/api/books/{book_id}/topic")
def set_topic(book_id: str, change: TopicChange):
    con = db()
    con.execute("INSERT OR REPLACE INTO overrides (id, topic) VALUES (?, ?)", (book_id, change.topic))
    con.commit()
    return {"ok": True}


@app.post("/api/books/{book_id}/open")
def open_book(book_id: str):
    """Oeffnet die lokale Kopie im Standard-PDF/EPUB-Programm."""
    r = db().execute("SELECT file_type FROM books WHERE id=?", (book_id,)).fetchone()
    if not r:
        raise HTTPException(404)
    open_file(os.path.join(CACHE, f"{book_id}.{r['file_type']}"))
    return {"ok": True}


def open_file(path):
    """Oeffnet eine Datei mit dem Standardprogramm des Systems."""
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


@app.post("/api/refresh")
def refresh():
    threading.Thread(target=run_update, daemon=True).start()
    return {"ok": True}


@app.get("/api/status")
def status():
    return UPDATE


class ChatRequest(BaseModel):
    question: str
    session: str | None = None


@app.post("/api/chat")
def chat(req: ChatRequest):
    """Streamt die Antwort als NDJSON (eine Zeile pro Event)."""
    from chat import stream_chat

    def lines():
        try:
            for ev in stream_chat(req.question, req.session):
                yield json.dumps(ev, ensure_ascii=False) + "\n"
        except Exception as e:  # Fehler im Chat anzeigen statt die Verbindung abzubrechen
            yield json.dumps({"t": "error", "v": str(e)}, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


@app.get("/cover/{book_id}.jpg")
def cover(book_id: str):
    path = os.path.join(COVERS, os.path.basename(book_id) + ".jpg")
    if not os.path.exists(path):
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "max-age=86400"})


@app.get("/")
def index():
    return FileResponse(os.path.join(HERE, "static", "index.html"), headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=HOST, port=PORT)

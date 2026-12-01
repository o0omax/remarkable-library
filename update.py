"""Bringt die Bibliothek auf den Stand des reMarkable: Index, Embeddings, Themen fuer neue Buecher.

Laeuft automatisch beim Start der App und ueber den Button "Aktualisieren".
Manuell:  .venv\\Scripts\\python update.py
"""
import json
import os
import sqlite3
from collections import Counter

import numpy as np

import build_index
from cluster import book_text
from config import DB, EMB, EMB_IDS, MODEL, PASSAGES
from topic_rules import TopicRules

NEIGHBOURS = 7

_model = None


def model():
    global _model
    if _model is None:
        from fastembed import TextEmbedding
        _model = TextEmbedding(MODEL)
    return _model


def load_embeddings():
    if not os.path.exists(EMB):
        return np.zeros((0, 0), dtype=np.float32), []
    with open(EMB_IDS) as f:
        return np.load(EMB), json.load(f)


def update_embeddings(con, refresh, removed):
    """Entfernt geloeschte, berechnet neue/geaenderte und fehlende Embeddings."""
    emb, ids = load_embeddings()
    book_ids = {r[0] for r in con.execute("SELECT id FROM books")}
    drop = set(removed) | set(refresh) | (set(ids) - book_ids)
    keep = [i for i, b in enumerate(ids) if b not in drop]
    emb, ids = emb[keep], [ids[i] for i in keep]
    todo = sorted(book_ids - set(ids))
    if todo:
        rows = {r[0]: r[1:] for r in con.execute(
            f"SELECT id, name, title, folder, snippet FROM books WHERE id IN ({','.join('?' * len(todo))})", todo)}
        new = np.array(list(model().embed([book_text(*rows[i]) for i in todo])), dtype=np.float32)
        new /= np.linalg.norm(new, axis=1, keepdims=True)
        emb = np.vstack([emb, new]) if len(emb) else new
        ids += todo
    np.save(EMB, emb)
    with open(EMB_IDS, "w") as f:
        json.dump(ids, f)
    return emb, ids


def auto_assign(con, emb, ids):
    """Vergibt Themen fuer Buecher ohne Thema: zuerst feste Regeln (topic_rules.json),
    sonst wie die aehnlichsten bereits zugeordneten Buecher."""
    rules = TopicRules()
    con.execute("CREATE TABLE IF NOT EXISTS assigned (id TEXT PRIMARY KEY, topic TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS overrides (id TEXT PRIMARY KEY, topic TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS auto_assigned (id TEXT PRIMARY KEY, topic TEXT)")
    # Eintraege zu geloeschten Buechern aufraeumen
    for table in ("assigned", "overrides", "auto_assigned"):
        con.execute(f"DELETE FROM {table} WHERE id NOT IN (SELECT id FROM books)")
    known = dict(con.execute("SELECT id, topic FROM assigned"))
    known.update(con.execute("SELECT id, topic FROM overrides"))
    auto = dict(con.execute("SELECT id, topic FROM auto_assigned"))
    pos = {b: n for n, b in enumerate(ids)}
    folder_topics = rules.folder_topics
    labelled = [b for b in known if b in pos and known[b] not in folder_topics]
    result = []
    for book_id, name, folder in con.execute("SELECT id, name, folder FROM books").fetchall():
        if book_id in known or book_id in auto:
            continue
        topic = rules.match(name, folder)
        if not topic and book_id in pos and labelled:
            scores = emb[[pos[b] for b in labelled]] @ emb[pos[book_id]]
            top = np.argsort(-scores)[:NEIGHBOURS]
            votes = Counter()
            for t in top:
                votes[known[labelled[t]]] += float(scores[t])
            topic = votes.most_common(1)[0][0]
        if not topic:
            continue
        con.execute("INSERT INTO auto_assigned (id, topic) VALUES (?, ?)", (book_id, topic))
        result.append((name, topic))
    return result


def update_library():
    added, changed, removed = build_index.update()
    con = sqlite3.connect(DB)
    try:
        emb, ids = update_embeddings(con, changed, removed)
        new_topics = auto_assign(con, emb, ids)
        con.commit()
    finally:
        con.close()
    result = {"added": len(added), "changed": len(changed), "removed": len(removed), "assigned": new_topics}
    if PASSAGES:
        # Volltext-Index fuer search_passages; beim ersten Mal einige Minuten, danach nur neue Buecher
        import passages
        result["passages"] = passages.sync()[0]
    return result


if __name__ == "__main__":
    r = update_library()
    print(f"{r['added']} neu, {r['changed']} geaendert, {r['removed']} entfernt")
    for name, topic in r["assigned"]:
        print(f"  {name}  ->  {topic}")

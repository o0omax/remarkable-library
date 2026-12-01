"""Berechnet Embeddings (Titel + Textanfang) und gruppiert die Buecher in Cluster.

Schreibt embeddings.npy / embedding_ids.json und books.cluster.
Danach die Cluster benennen: automatisch mit name_clusters.py (Claude API)
oder von Hand in topics.json (Vorlage: clusters_preview.txt, topics.example.json).

Aufruf:  python cluster.py [ANZAHL_CLUSTER]
"""
import json
import os
import sqlite3
import sys

import numpy as np
from fastembed import TextEmbedding
from sklearn.cluster import AgglomerativeClustering

from config import CLUSTER_PREVIEW, DB, EMB, EMB_IDS, MODEL, N_CLUSTERS, TOPICS


def n_clusters(n_books):
    """Anzahl Cluster: Kommandozeile > Config > automatisch (~1 Cluster pro 8 Buecher)."""
    n = int(sys.argv[1]) if len(sys.argv) > 1 else N_CLUSTERS
    if n <= 0:
        n = round(n_books / 8)
    return max(2, min(n, n_books))


def book_text(name, title, folder, snippet):
    name = os.path.splitext(name)[0]
    parts = [name]
    if title and title.lower() not in name.lower():
        parts.append(title)
    parts.append((snippet or "")[:600])
    return " | ".join(parts)


def main():
    con = sqlite3.connect(DB)
    rows = con.execute("SELECT id, name, title, folder, snippet FROM books ORDER BY id").fetchall()
    if len(rows) < 2:
        raise SystemExit("Zu wenige Buecher im Index - zuerst build_index.py ausfuehren.")
    k = n_clusters(len(rows))
    ids = [r[0] for r in rows]
    texts = [book_text(*r[1:]) for r in rows]

    model = TextEmbedding(MODEL)
    emb = np.array(list(model.embed(texts, batch_size=32)), dtype=np.float32)
    emb /= np.linalg.norm(emb, axis=1, keepdims=True)
    np.save(EMB, emb)
    with open(EMB_IDS, "w") as f:
        json.dump(ids, f)

    # Ward auf normierten Vektoren ~ Cosinus-Aehnlichkeit, liefert ausgeglichene Cluster
    labels = AgglomerativeClustering(n_clusters=k, linkage="ward").fit_predict(emb)
    con.executemany("UPDATE books SET cluster=? WHERE id=?", [(int(l), i) for l, i in zip(labels, ids)])
    con.commit()

    # Vorschau zum Benennen: pro Cluster die Titel naechst am Zentrum
    with open(CLUSTER_PREVIEW, "w", encoding="utf-8") as out:
        for c in range(k):
            idx = np.where(labels == c)[0]
            center = emb[idx].mean(axis=0)
            order = idx[np.argsort(-emb[idx] @ center)]
            folders = {}
            for i in idx:
                folders[rows[i][3]] = folders.get(rows[i][3], 0) + 1
            top_folders = sorted(folders.items(), key=lambda x: -x[1])[:3]
            out.write(f"## {c}  ({len(idx)} Buecher)  Ordner: {top_folders}\n")
            for i in order[:40]:
                out.write(f"   {os.path.splitext(rows[i][1])[0][:90]}\n")
            out.write("\n")
    print(f"{len(ids)} Buecher in {k} Clustern -> {CLUSTER_PREVIEW}")
    if os.path.exists(TOPICS):
        print(f"Hinweis: {TOPICS} passt nicht mehr zu den neuen Clustern - "
              "neu benennen (python name_clusters.py --force) oder von Hand anpassen.")
    elif os.environ.get("ANTHROPIC_API_KEY"):
        import name_clusters
        sys.argv = sys.argv[:1]
        name_clusters.main()
    else:
        print("Cluster benennen: ANTHROPIC_API_KEY setzen und name_clusters.py ausfuehren, "
              "oder topics.json von Hand anlegen (Vorlage: topics.example.json).")


if __name__ == "__main__":
    main()

"""Optional: let Claude name the clusters and build topics.json.

Needs the `anthropic` package and ANTHROPIC_API_KEY in the environment. For every cluster a
few representative titles and the first characters of their text are sent to the Claude API
(nothing else leaves your machine). Without a key, name the clusters by hand in topics.json.

Usage:
    python name_clusters.py              # writes topics.json (refuses to overwrite)
    python name_clusters.py --force      # overwrite an existing topics.json
    python name_clusters.py --dry-run    # only print what would be sent
    python name_clusters.py --language German
"""
import argparse
import json
import os
import sqlite3
import sys

import numpy as np
from pydantic import BaseModel

from config import CLAUDE_MODEL, DB, EMB, EMB_IDS, TOPICS

TITLES_PER_CLUSTER = 12
SNIPPET_CHARS = 200
# models that support server-side refusal fallbacks (fallbacks="default")
FALLBACK_MODELS = ("claude-opus-5", "claude-fable-5", "claude-mythos-5", "claude-sonnet-5-5")


class Topic(BaseModel):
    name: str
    clusters: list[int]


class Group(BaseModel):
    name: str
    topics: list[Topic]


class TopicTree(BaseModel):
    groups: list[Group]


PROMPT = """Below are the clusters of a personal e-book library. Each cluster was formed automatically \
from text embeddings; for each you see its most typical titles and the first words of their text.

Build a topic structure for browsing the library:
- Give every cluster a short, specific topic name (1-4 words), e.g. "Stoic Philosophy", not "Books".
- Clusters that clearly cover the same subject may share one topic (list all their numbers).
- Put the topics into 3-8 broad groups, e.g. "Fiction", "Philosophy & Religion", "Science".
- Every cluster number must appear exactly once.
- {language}

{clusters}"""


def representative_books(con):
    """cluster -> list of (title, snippet), most typical books first."""
    rows = con.execute("SELECT id, name, snippet, cluster FROM books WHERE cluster IS NOT NULL").fetchall()
    if not rows:
        raise SystemExit("No clusters yet - run cluster.py first.")
    emb, pos = None, {}
    if os.path.exists(EMB) and os.path.exists(EMB_IDS):
        emb = np.load(EMB)
        with open(EMB_IDS) as f:
            pos = {b: n for n, b in enumerate(json.load(f))}
    clusters = {}
    for book_id, name, snippet, c in rows:
        clusters.setdefault(c, []).append((book_id, os.path.splitext(name)[0], snippet or ""))
    out = {}
    for c, books in sorted(clusters.items()):
        with_emb = [b for b in books if b[0] in pos]
        if emb is not None and with_emb:
            vecs = emb[[pos[b[0]] for b in with_emb]]
            order = np.argsort(-(vecs @ vecs.mean(axis=0)))
            books = [with_emb[i] for i in order] + [b for b in books if b[0] not in pos]
        out[c] = [(title, snippet[:SNIPPET_CHARS]) for _, title, snippet in books[:TITLES_PER_CLUSTER]]
    return out


def build_prompt(reps, language):
    parts = []
    for c, books in reps.items():
        lines = "\n".join(f"  - {t[:120]}" + (f"  [{s}]" if s else "") for t, s in books)
        parts.append(f"## Cluster {c}\n{lines}")
    lang = (f"Write all names in {language}." if language
            else "Write the names in the language most of the titles are written in.")
    return PROMPT.format(language=lang, clusters="\n\n".join(parts))


def ask_claude(prompt):
    try:
        import anthropic
    except ImportError:
        raise SystemExit("The `anthropic` package is missing: pip install anthropic")
    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
    kwargs = {}
    if CLAUDE_MODEL.startswith(FALLBACK_MODELS):
        # on a policy decline, the API retries on a recommended fallback model
        kwargs = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    try:
        response = client.beta.messages.parse(
            model=CLAUDE_MODEL,
            max_tokens=16000,
            output_config={"effort": "medium"},
            messages=[{"role": "user", "content": prompt}],
            output_format=TopicTree,
            **kwargs,
        )
    except anthropic.AuthenticationError:
        raise SystemExit("ANTHROPIC_API_KEY was rejected.")
    except anthropic.RateLimitError:
        raise SystemExit("Rate limited by the Claude API - try again later.")
    except anthropic.APIStatusError as e:
        raise SystemExit(f"Claude API error {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        raise SystemExit("Could not reach the Claude API.")
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise SystemExit(f"No usable answer from Claude (stop_reason={response.stop_reason}).")
    return response.parsed_output


def clean(tree, valid):
    """Drops unknown and duplicate cluster numbers and empty topics/groups."""
    seen = set()
    groups = []
    for g in tree.groups:
        topics = []
        for t in g.topics:
            cs = [c for c in dict.fromkeys(t.clusters) if c in valid and c not in seen]
            seen.update(cs)
            if cs:
                topics.append({"name": t.name.strip(), "clusters": cs})
        if topics:
            groups.append({"name": g.name.strip(), "topics": topics})
    return {"groups": groups}, sorted(valid - seen)


def main():
    ap = argparse.ArgumentParser(description="Name the clusters with Claude and write topics.json.")
    ap.add_argument("--force", action="store_true", help="overwrite an existing topics.json")
    ap.add_argument("--dry-run", action="store_true", help="only print the prompt, send nothing")
    ap.add_argument("--language", help="language of the topic names (default: language of the titles)")
    a = ap.parse_args()

    if os.path.exists(TOPICS) and not (a.force or a.dry_run):
        raise SystemExit(f"{TOPICS} exists - use --force to replace it.")
    con = sqlite3.connect(DB)
    reps = representative_books(con)
    prompt = build_prompt(reps, a.language)
    if a.dry_run:
        sys.stdout.reconfigure(encoding="utf-8")
        print(prompt)
        return
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set - name the clusters by hand in topics.json "
                         "(see topics.example.json and clusters_preview.txt).")
    print(f"Sending {len(reps)} clusters ({sum(map(len, reps.values()))} titles) to {CLAUDE_MODEL} ...")
    topics, unnamed = clean(ask_claude(prompt), set(reps))
    with open(TOPICS, "w", encoding="utf-8") as f:
        json.dump(topics, f, ensure_ascii=False, indent=2)
    for g in topics["groups"]:
        print(g["name"])
        for t in g["topics"]:
            print(f"   {t['name']}  (clusters {', '.join(map(str, t['clusters']))})")
    if unnamed:
        print(f"Not named (shown as unsorted): clusters {unnamed}")
    print(f"-> {TOPICS}")


if __name__ == "__main__":
    main()

# reMarkable Library

A local library app for the PDFs and EPUBs on your **reMarkable** tablet. It reads the
documents that the reMarkable desktop app already mirrors to your computer, makes them
searchable by meaning, sorts them into topics automatically, and lets Claude read and cite
them through an MCP server.

Everything runs on your machine. Nothing is uploaded, and no hosted service is involved.

![Library view with automatically clustered topics](docs/screenshot-library.png)

*Screenshots show the demo library of public-domain classics (`python demo/run_demo.py`).*

## Features

- **Semantic search.** Search by title or by content ("books about grief", "negotiation",
  "statistics"). A local multilingual embedding model ([fastembed](https://github.com/qdrant/fastembed))
  compares your query with the title and opening text of every document.
- **Auto-clustering.** Books are grouped by similarity (agglomerative clustering on the
  embeddings), so a library of hundreds of books gets a browsable topic structure without
  manual tagging. New books are sorted in automatically by their nearest neighbours.
- **Optional cluster naming with Claude.** If `ANTHROPIC_API_KEY` is set, `name_clusters.py`
  asks Claude to name each cluster and group the topics. Without a key you name them by hand.
- **Full-text RAG over the whole library.** Every book is split into short passages that are indexed
  twice: with a fast local embedding model (meaning) and with SQLite FTS5 (keywords). A hybrid search
  merges both rankings and returns the best passages with book and page. Indexing ~300 books takes
  minutes on a laptop; afterwards only new books are processed.
- **MCP server for Claude.** Gives Claude Code or Claude Desktop read-only tools to search passages
  across all books, find books, read the table of contents, search inside a book, and read pages,
  so answers can cite book and page.
- **Chat in the web app.** Ask questions about your library from the browser. Uses your local
  [Claude Code](https://claude.com/claude-code) installation with only the library tools enabled.
- **Similar books, covers, manual topic overrides.** The library also shows covers, finds similar
  books, and lets you move a book to another topic in the UI. Clicking a book opens it in your
  PDF/EPUB reader.
- **md2rm.** Converts Markdown into a native reMarkable notebook with typed text (`.rmdoc`):
  headings, bold paragraphs, bullet lists, checkboxes and page breaks. Optionally uploads it
  directly to the reMarkable cloud with [rmapi](https://github.com/ddvk/rmapi).

| Semantic search | Chat with citations |
|---|---|
| ![Semantic search for "loneliness and the sea"](docs/screenshot-search.png) | ![Chat answer citing book and page](docs/screenshot-chat.png) |

## How it works

```
reMarkable desktop app ──mirrors──▶ local cache (<uuid>.pdf / .epub / .metadata)
                                          │
                     build_index.py ──────┤  titles, folders, first 1500 chars, covers
                                          ▼
                                     library.db (SQLite) + covers/
                                          │
                       cluster.py ────────┤  embeddings (fastembed) + clustering
                                          ▼
                     embeddings.npy, books.cluster
                                          │
             name_clusters.py (optional) ─┤  Claude names the clusters ─▶ topics.json
                                          │
                     passages.py ─────────┤  full text ▶ passages ▶ embeddings + FTS5 index
                                          ▼
                                     passages.db
          app.py (FastAPI + static/index.html)        mcp_server.py (stdio MCP)
          http://127.0.0.1:47821                      tools for Claude Code / Desktop
```

| File | Purpose |
|---|---|
| `config.py` | All settings: defaults, then `config.toml`, then `RM_*` environment variables |
| `build_index.py` | Reads the reMarkable cache into `library.db`, renders covers (incremental) |
| `cluster.py` | Computes embeddings and clusters; writes `clusters_preview.txt` |
| `name_clusters.py` | Optional: names clusters with the Claude API and writes `topics.json` |
| `assign_topics.py` | Optional: fixed topics from rules in `topic_rules.json` (by folder or title prefix) |
| `passages.py` | Full-text passage index and hybrid search (RAG); `python passages.py "query"` to try it |
| `update.py` | Incremental sync: new, changed and deleted books, embeddings, topics, passages |
| `app.py`, `static/` | Web app (runs `update.py` on start and on "refresh") |
| `mcp_server.py` | MCP server (read-only tools) |
| `chat.py` | Chat backend: runs `claude -p` with only the library MCP server |
| `md2rm.py` | Markdown to reMarkable notebook (`.rmdoc`), optional cloud upload |
| `rm_tree.py` | Prints the folder tree of your reMarkable from the local cache |
| `Bibliothek.pyw` | Windows launcher: starts the app without a console window and opens the browser |

A book's topic is chosen in this order: your manual change in the app > a rule from
`topic_rules.json` > the topic of its most similar books > the name of its cluster in `topics.json`.

## Try it without a reMarkable

```bash
pip install -r requirements.txt
python demo/run_demo.py      # -> http://127.0.0.1:47822
```

This generates 47 public-domain classics as small PDFs (cover plus a short description, not
the full books) in the reMarkable cache format, indexes and clusters them, and starts the app.
It uses its own folders (`demo/cache`, `demo/data`) and never touches your real library.

## Setup

Requirements: Python 3.11+, the [reMarkable desktop app](https://remarkable.com/download)
(signed in and synced once, so your documents are in its local cache).

```bash
git clone <this repo> remarkable-library
cd remarkable-library
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Optionally copy `config.example.toml` to `config.toml`, e.g. to index only one folder:

```toml
root_folder = "Books"   # only this reMarkable folder and its subfolders; "" = everything
```

Build the library (the first run downloads the embedding model, about 1 GB):

```bash
python build_index.py      # index + covers
python cluster.py          # embeddings + clusters
python name_clusters.py    # optional, needs ANTHROPIC_API_KEY (see below)
python passages.py         # full-text index for RAG (minutes; the app also does this on start)
python app.py              # -> http://127.0.0.1:47821
```

After that, the app syncs itself on start and when you click refresh. Run `cluster.py` again
only when you want to recluster from scratch.

### Naming the clusters

**With Claude:** set `ANTHROPIC_API_KEY` in your environment (never put it in a file in this repo)
and run `python name_clusters.py`. Claude proposes a name for each cluster and groups the topics;
the result is written to `topics.json`, which you can edit freely. `--dry-run` shows exactly
what would be sent, `--language German` sets the language of the names, `--force` replaces an
existing `topics.json`. The model is set by `claude_model` in the config (default `claude-opus-5-5`).
`cluster.py` runs the naming step automatically when the key is set and no `topics.json` exists yet.

**By hand:** look at `clusters_preview.txt` and write `topics.json` following `topics.example.json`.
Clusters without a name appear as "Cluster 0", "Cluster 1", … in the group "Unsortiert" (unsorted),
so the automatic grouping is usable even without names.

**Fixed rules (optional):** `topic_rules.json` (see `topic_rules.example.json`) pins topics by
reMarkable folder (e.g. a folder of articles) or by title prefix. Apply with `python assign_topics.py`.

### MCP server for Claude

```bash
claude mcp add --scope user remarkable-library -- <path>/.venv/Scripts/python.exe <path>/mcp_server.py
```

For Claude Desktop, add the same command and argument to `claude_desktop_config.json`. Tools:
`search_passages`, `list_topics`, `list_books`, `find_books`, `get_book`, `read_book`, `search_in_book`,
`similar_books`. All tools are read-only.

### How answering a question works (RAG)

1. Claude calls `search_passages` with a phrasing of the question. The query is embedded locally and
   compared with every passage (semantic ranking); in parallel SQLite FTS5 ranks passages by keywords
   (BM25). Reciprocal rank fusion merges both lists, so a passage scores well if it matches the
   meaning, the exact terms, or both.
2. Claude reads the surrounding pages of promising hits with `read_book`, searches again with other
   words if needed, and answers with book and page for every statement.

Passages are about 800 characters, split at sentence ends and overlapping, and never cross a page
boundary, so every hit has an exact page number. The passage model
(`minishlab/potion-multilingual-128M`, static embeddings) is roughly 500× faster on a CPU than the
transformer used for clustering, which makes indexing the full text of a whole library practical;
the keyword ranking makes up for its lower precision.

### md2rm

```bash
python md2rm.py examples/md2rm_example.md            # -> examples/md2rm_example.rmdoc, import it in the desktop app
python md2rm.py notes.md --upload /Notes              # upload directly (needs rmapi, connected once)
```

Known limitation: bold/italic inside a paragraph is written but not yet displayed by the
reMarkable apps; numbered lists are kept as plain text.

## Configuration

| `config.toml` key | Environment variable | Default |
|---|---|---|
| `remarkable_cache` | `RM_REMARKABLE_CACHE` | Windows `%APPDATA%\remarkable\desktop`, macOS `~/Library/Containers/com.remarkable.desktop/...` |
| `root_folder` | `RM_ROOT_FOLDER` | `""` (whole library) |
| `data_dir` | `RM_DATA_DIR` | project folder |
| `host`, `port` | `RM_HOST`, `RM_PORT` | `127.0.0.1`, `47821` |
| `embedding_model` | `RM_EMBEDDING_MODEL` | `sentence-transformers/paraphrase-multilingual-mpnet-base-v2` |
| `n_clusters` | `RM_N_CLUSTERS` | `0` = about one cluster per 8 books |
| `passages` | `RM_PASSAGES` | `1` (full-text passage index on) |
| `passage_model` | `RM_PASSAGE_MODEL` | `minishlab/potion-multilingual-128M` |
| `claude_model` | `RM_CLAUDE_MODEL` | `claude-opus-5-5` |
| `rmapi` | `RM_RMAPI` | `tools/rmapi/` or `PATH` |

`RM_CONFIG` points to a different config file.

## Privacy

- The index, covers, embeddings, full-text passages and topic names stay in local files
  (`library.db`, `passages.db`, `covers/`, `embeddings.npy`, `topics.json`), all of which are
  git-ignored. The embedding models run locally.
- The web app listens on `127.0.0.1` only.
- Data leaves your machine only when you use Claude:
  - `name_clusters.py` sends a few titles and the first 200 characters of their text per cluster
    to the Claude API (check with `--dry-run`).
  - The chat and the MCP server give Claude the passages it finds and reads to answer your question.
- Don't commit your library or publish screenshots of it. The screenshots in this README come from
  the demo library (`demo/`), which only contains public-domain titles.

## Notes

- Tested on Windows. The macOS cache path and file opening on macOS/Linux are implemented but
  untested; set `remarkable_cache` if your path differs.
- The web interface and some code comments are in German.
- Only PDFs and EPUBs are indexed; handwritten notebooks and the trash are skipped.

## License

MIT

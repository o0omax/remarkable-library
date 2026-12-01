"""Central settings. Defaults < config.toml < environment variables (RM_*).

Copy config.example.toml to config.toml to change settings, or set e.g.
RM_ROOT_FOLDER=Books / RM_PORT=8000 in the environment.
"""
import os
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.environ.get("RM_CONFIG", os.path.join(HERE, "config.toml"))


def _default_cache():
    """Where the reMarkable desktop app mirrors your documents."""
    if sys.platform == "win32":
        return os.path.expandvars(r"%APPDATA%\remarkable\desktop")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Containers/com.remarkable.desktop/Data/Library/"
                                  "Application Support/remarkable/desktop")
    return os.path.expanduser("~/.local/share/remarkable/desktop")


DEFAULTS = {
    "remarkable_cache": _default_cache(),
    "root_folder": "",          # only index this reMarkable folder (and subfolders); "" = everything
    "data_dir": HERE,           # where library.db, covers/, embeddings are stored
    "host": "127.0.0.1",
    "port": 47821,
    "embedding_model": "sentence-transformers/paraphrase-multilingual-mpnet-base-v2",
    "n_clusters": 0,            # 0 = automatic (about one cluster per 8 books)
    "passages": 1,              # 1 = full-text passage index for search_passages (RAG), 0 = off
    "passage_model": "minishlab/potion-multilingual-128M",  # fast static embeddings for passages
    "claude_model": "claude-opus-5-5",  # only used by name_clusters.py
    "rmapi": "",                # path to the rmapi binary for md2rm --upload; "" = tools/rmapi or PATH
}
_INT_KEYS = {"port", "n_clusters", "passages"}


def _load():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "rb") as f:
            cfg.update({k: v for k, v in tomllib.load(f).items() if k in DEFAULTS})
    for key in DEFAULTS:
        val = os.environ.get("RM_" + key.upper())
        if val is not None:
            cfg[key] = int(val) if key in _INT_KEYS else val
    for key in ("remarkable_cache", "data_dir", "rmapi"):
        if cfg[key]:
            cfg[key] = os.path.abspath(os.path.expanduser(os.path.expandvars(str(cfg[key]))))
    cfg["root_folder"] = str(cfg["root_folder"]).strip("/")
    return cfg


settings = _load()

CACHE = settings["remarkable_cache"]
ROOT_FOLDER = settings["root_folder"]
DATA_DIR = settings["data_dir"]
HOST = settings["host"]
PORT = int(settings["port"])
MODEL = settings["embedding_model"]
N_CLUSTERS = int(settings["n_clusters"])
CLAUDE_MODEL = settings["claude_model"]
RMAPI = settings["rmapi"]
PASSAGES = bool(int(settings["passages"]))
PASSAGE_MODEL = settings["passage_model"]

DB = os.path.join(DATA_DIR, "library.db")
COVERS = os.path.join(DATA_DIR, "covers")
EMB = os.path.join(DATA_DIR, "embeddings.npy")
EMB_IDS = os.path.join(DATA_DIR, "embedding_ids.json")
CLUSTER_PREVIEW = os.path.join(DATA_DIR, "clusters_preview.txt")
PASSAGES_DB = os.path.join(DATA_DIR, "passages.db")       # full-text passages + their embeddings
TOPICS = os.path.join(DATA_DIR, "topics.json")            # cluster -> topic names (see topics.example.json)
TOPIC_RULES = os.path.join(DATA_DIR, "topic_rules.json")  # optional fixed rules (see topic_rules.example.json)

"""Try the app without a reMarkable: builds the demo library and starts the app on port 47822.

    python demo/run_demo.py

Uses its own folders (demo/cache, demo/data) and never touches your real library.
"""
import os
import shutil
import subprocess
import sys

DEMO = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(DEMO)
CACHE = os.path.join(DEMO, "cache")
DATA = os.path.join(DEMO, "data")

os.environ.update({
    "RM_CONFIG": os.path.join(DEMO, "none.toml"),  # ignore your config.toml
    "RM_REMARKABLE_CACHE": CACHE,
    "RM_DATA_DIR": DATA,
    "RM_ROOT_FOLDER": "",
    "RM_N_CLUSTERS": "6",
    "RM_PORT": os.environ.get("RM_PORT", "47822"),
})


def run(script, *args):
    subprocess.run([sys.executable, os.path.join(ROOT, script), *args], check=True, cwd=ROOT)


if not os.path.isdir(CACHE):
    run("demo/make_demo_library.py", CACHE)
os.makedirs(DATA, exist_ok=True)
if not os.path.exists(os.path.join(DATA, "embeddings.npy")):
    run("build_index.py")
    run("cluster.py")
if not os.path.exists(os.path.join(DATA, "topics.json")):
    # names as name_clusters.py would suggest them; without an API key the clusters stay "Cluster N"
    shutil.copy(os.path.join(DEMO, "topics.json"), os.path.join(DATA, "topics.json"))
run("app.py")

"""Zeigt den Ordnerbaum des reMarkable aus dem lokalen Cache der Desktop-App.

Die App spiegelt alle Dokumente in einen lokalen Ordner (remarkable_cache in config.py).
Jede <uuid>.metadata enthaelt visibleName, type und parent.
"""
import json
import os
import sys
from collections import defaultdict

from config import CACHE


def load_items(cache=CACHE):
    items = {}
    for entry in os.scandir(cache):
        if not entry.name.endswith(".metadata"):
            continue
        uid = entry.name[: -len(".metadata")]
        try:
            with open(entry.path, encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if meta.get("deleted"):
            continue
        items[uid] = meta
    return items


def build_children(items):
    children = defaultdict(list)
    for uid, meta in items.items():
        parent = meta.get("parent") or ""
        # Eltern, die es nicht (mehr) gibt, unter der Wurzel einordnen
        if parent not in ("", "trash") and parent not in items:
            parent = ""
        children[parent].append(uid)
    return children


def print_tree(items, children, parent="", indent="", folders_only=False, out=sys.stdout):
    def sort_key(uid):
        m = items[uid]
        return (m.get("type") != "CollectionType", m.get("visibleName", "").lower())

    for uid in sorted(children.get(parent, []), key=sort_key):
        meta = items[uid]
        is_folder = meta.get("type") == "CollectionType"
        if folders_only and not is_folder:
            continue
        name = meta.get("visibleName", uid)
        out.write(f"{indent}{'[D] ' if is_folder else '    '}{name}\n")
        if is_folder:
            print_tree(items, children, uid, indent + "    ", folders_only, out)


def main():
    folders_only = "--folders" in sys.argv
    show_trash = "--trash" in sys.argv
    items = load_items()
    children = build_children(items)

    out = sys.stdout
    out.reconfigure(encoding="utf-8")
    print_tree(items, children, "", "", folders_only, out)
    if show_trash and children.get("trash"):
        out.write("\n[Papierkorb]\n")
        print_tree(items, children, "trash", "    ", folders_only, out)

    n_folders = sum(m.get("type") == "CollectionType" for m in items.values())
    out.write(f"\n{n_folders} Ordner, {len(items) - n_folders} Dokumente\n")


if __name__ == "__main__":
    main()

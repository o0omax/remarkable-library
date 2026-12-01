"""Optional fixed topic rules from topic_rules.json (see topic_rules.example.json).

- folder_rules:   books in a reMarkable folder (or below it) always get this topic.
                  The longest matching folder wins.
- title_prefixes: {topic: [title prefixes]}; a book whose name starts with a prefix gets the topic.
                  The longest matching prefix wins.
"""
import json
import os
import unicodedata

from config import TOPIC_RULES


def _norm(s):
    return unicodedata.normalize("NFC", s).lower()


class TopicRules:
    def __init__(self, path=TOPIC_RULES):
        data = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        self.folder_rules = sorted(
            ((r["folder"].strip("/"), r["topic"]) for r in data.get("folder_rules", [])),
            key=lambda r: -len(r[0]))
        self.prefixes = sorted(
            ((_norm(p), t) for t, ps in data.get("title_prefixes", {}).items() for p in ps),
            key=lambda p: -len(p[0]))

    @property
    def folder_topics(self):
        """Topics that come from folders, not content (excluded when guessing topics by similarity)."""
        return {t for _, t in self.folder_rules}

    def by_folder(self, folder):
        folder = folder or ""
        return next((t for f, t in self.folder_rules if folder == f or folder.startswith(f + "/")), None)

    def by_title(self, name):
        stem = _norm(os.path.splitext(name)[0])
        return next((t for p, t in self.prefixes if stem.startswith(p)), None)

    def match(self, name, folder):
        return self.by_folder(folder) or self.by_title(name)

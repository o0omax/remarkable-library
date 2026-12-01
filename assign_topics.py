"""Assigns books to fixed topics using the rules in topic_rules.json (table `assigned`).

Priority when displaying: manual change in the app > these rules > similarity guess > cluster.
Optional: without topic_rules.json nothing is assigned and the cluster topics are used.
Run again after editing topic_rules.json.
"""
import sqlite3

from config import DB, TOPIC_RULES
from topic_rules import TopicRules


def main():
    rules = TopicRules()
    if not (rules.folder_rules or rules.prefixes):
        print(f"No rules found in {TOPIC_RULES} (see topic_rules.example.json).")
    con = sqlite3.connect(DB)
    con.execute("CREATE TABLE IF NOT EXISTS assigned (id TEXT PRIMARY KEY, topic TEXT)")
    con.execute("DELETE FROM assigned")
    missing = []
    for book_id, name, folder in con.execute("SELECT id, name, folder FROM books").fetchall():
        topic = rules.match(name, folder)
        if topic:
            con.execute("INSERT INTO assigned (id, topic) VALUES (?, ?)", (book_id, topic))
        else:
            missing.append(name)
    con.commit()
    print(f"{con.execute('SELECT COUNT(*) FROM assigned').fetchone()[0]} assigned, {len(missing)} without a rule")
    for m in missing:
        print("  -", m)


if __name__ == "__main__":
    main()

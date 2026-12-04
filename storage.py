import json
import sqlite3

from market import defaults


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS profiles (
                alias TEXT PRIMARY KEY, label TEXT NOT NULL, rules TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS app_state (
                id INTEGER PRIMARY KEY CHECK(id = 1), active TEXT
            );
            CREATE TABLE IF NOT EXISTS offers (
                alias TEXT NOT NULL, lot_id INTEGER NOT NULL, snapshot TEXT NOT NULL,
                pending INTEGER NOT NULL CHECK(pending IN (0, 1)),
                created_at INTEGER NOT NULL DEFAULT (CAST(strftime('%s', 'now') AS INTEGER)),
                PRIMARY KEY (alias, lot_id)
            );
        """)

    def profiles(self):
        return list(self.db.execute("SELECT alias, label FROM profiles ORDER BY alias"))

    def active(self):
        row = self.db.execute("SELECT active FROM app_state WHERE id = 1").fetchone()
        return row["active"] if row else None

    def select(self, alias):
        with self.db:
            self.db.execute(
                "INSERT INTO app_state(id, active) VALUES(1, ?) "
                "ON CONFLICT(id) DO UPDATE SET active = excluded.active",
                (alias,),
            )

    def add(self, alias, label):
        with self.db:
            self.db.execute(
                "INSERT INTO profiles VALUES(?, ?, ?) "
                "ON CONFLICT(alias) DO UPDATE SET label = excluded.label",
                (alias, label, json.dumps(defaults())),
            )
            self.select(alias)

    def get_rules(self, alias):
        row = self.db.execute("SELECT rules FROM profiles WHERE alias = ?", (alias,)).fetchone()
        return {**defaults(), **json.loads(row["rules"])} if row else None

    def save_rules(self, alias, rules):
        with self.db:
            self.db.execute("UPDATE profiles SET rules = ? WHERE alias = ?", (json.dumps(rules), alias))

    def remember(self, alias, snapshot):
        with self.db:
            result = self.db.execute(
                "INSERT OR IGNORE INTO offers(alias, lot_id, snapshot, pending) VALUES(?, ?, ?, 1)",
                (alias, snapshot["lot"]["id"], json.dumps(snapshot, ensure_ascii=False)),
            )
        return result.rowcount == 1

    def pending(self, alias, limit):
        rows = self.db.execute(
            "SELECT snapshot FROM offers WHERE alias = ? AND pending = 1 "
            "ORDER BY created_at, lot_id LIMIT ?", (alias, limit),
        )
        return [json.loads(row["snapshot"]) for row in rows]

    def sent(self, alias, lot_id):
        with self.db:
            self.db.execute("UPDATE offers SET pending = 0 WHERE alias = ? AND lot_id = ?", (alias, lot_id))

    def history(self, alias, limit=10):
        rows = self.db.execute(
            "SELECT snapshot FROM offers WHERE alias = ? ORDER BY created_at DESC, lot_id DESC LIMIT ?",
            (alias, limit),
        )
        return [json.loads(row["snapshot"]) for row in rows]

    def offer(self, alias, lot_id):
        row = self.db.execute(
            "SELECT snapshot FROM offers WHERE alias = ? AND lot_id = ?", (alias, lot_id),
        ).fetchone()
        return json.loads(row["snapshot"]) if row else None

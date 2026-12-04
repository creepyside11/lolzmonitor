import json
import logging
import os
import sqlite3
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.fernet import Fernet, InvalidToken

from market import defaults


LOG = logging.getLogger("lzt_monitor")


class Store:
    def __init__(self, path):
        self.key_path = Path(path).with_name("lzt-tokens.key")
        self.cipher = None
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS profiles (
                alias TEXT PRIMARY KEY, label TEXT NOT NULL, rules TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS profile_tokens (
                alias TEXT PRIMARY KEY REFERENCES profiles(alias),
                identity TEXT NOT NULL UNIQUE,
                encrypted_token BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS app_state (
                id INTEGER PRIMARY KEY CHECK(id = 1), active TEXT
            );
            CREATE TABLE IF NOT EXISTS offers (
                alias TEXT NOT NULL, lot_id INTEGER NOT NULL, snapshot TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'telegram',
                pending INTEGER NOT NULL CHECK(pending IN (0, 1)),
                created_at INTEGER NOT NULL DEFAULT (CAST(strftime('%s', 'now') AS INTEGER)),
                PRIMARY KEY (alias, lot_id)
            );
        """)
        if "category" not in {row["name"] for row in self.db.execute("PRAGMA table_info(offers)")}:
            self.db.execute("ALTER TABLE offers ADD COLUMN category TEXT NOT NULL DEFAULT 'telegram'")
        self.db.execute("CREATE INDEX IF NOT EXISTS offers_by_category ON offers(alias, category, pending, created_at)")

    def profiles(self):
        return list(self.db.execute("SELECT alias, label FROM profiles ORDER BY alias"))

    def active(self):
        row = self.db.execute("SELECT active FROM app_state WHERE id = 1").fetchone()
        return row["active"] if row else None

    def _select(self, alias):
        self.db.execute(
            "INSERT INTO app_state(id, active) VALUES(1, ?) "
            "ON CONFLICT(id) DO UPDATE SET active = excluded.active",
            (alias,),
        )

    def select(self, alias):
        with self.db:
            self._select(alias)

    def _upsert_profile(self, alias, label, rules=None):
        self.db.execute(
            "INSERT INTO profiles VALUES(?, ?, ?) "
            "ON CONFLICT(alias) DO UPDATE SET label = excluded.label",
            (alias, label, json.dumps(rules if rules is not None else defaults())),
        )
        self._select(alias)

    def add(self, alias, label):
        with self.db:
            self._upsert_profile(alias, label)

    def _token_cipher(self):
        if self.cipher is not None:
            return self.cipher
        try:
            key = self.key_path.read_bytes()
        except FileNotFoundError:
            key = Fernet.generate_key()
            with NamedTemporaryFile(dir=self.key_path.parent, prefix=".lzt-key-", delete=False) as file:
                temporary = Path(file.name)
                try:
                    file.write(key)
                    file.flush()
                    os.fsync(file.fileno())
                    os.replace(temporary, self.key_path)
                finally:
                    temporary.unlink(missing_ok=True)
        self.cipher = Fernet(key)
        return self.cipher

    def saved_tokens(self):
        rows = list(self.db.execute("SELECT alias, encrypted_token FROM profile_tokens"))
        if not rows:
            return {}
        try:
            cipher = self._token_cipher()
        except (OSError, ValueError):
            LOG.error("Не удалось открыть ключ шифрования API-токенов.")
            return {}
        tokens = {}
        for row in rows:
            try:
                tokens[row["alias"]] = cipher.decrypt(row["encrypted_token"]).decode("ascii")
            except (InvalidToken, UnicodeDecodeError):
                LOG.warning("Токен профиля %s требует повторного подключения.", row["alias"])
        return tokens

    def alias_for_identity(self, identity):
        row = self.db.execute("SELECT alias FROM profile_tokens WHERE identity = ?", (identity,)).fetchone()
        return row["alias"] if row else None

    def tronaccs_profiles(self):
        return {
            row["alias"] for row in self.db.execute(
                "SELECT alias FROM profile_tokens WHERE identity LIKE 'tronaccs:%'"
            )
        }

    def save_token(self, alias, label, identity, token):
        encrypted = self._token_cipher().encrypt(token.encode("ascii"))
        rules = defaults()
        if identity.startswith("tronaccs:"):
            rules["countries"] = []
        with self.db:
            self._upsert_profile(alias, label, rules)
            self.db.execute(
                "INSERT INTO profile_tokens(alias, identity, encrypted_token) VALUES(?, ?, ?) "
                "ON CONFLICT(alias) DO UPDATE SET identity = excluded.identity, "
                "encrypted_token = excluded.encrypted_token",
                (alias, identity, encrypted),
            )

    def get_rules(self, alias):
        row = self.db.execute("SELECT rules FROM profiles WHERE alias = ?", (alias,)).fetchone()
        return {**defaults(), **json.loads(row["rules"])} if row else None

    def save_rules(self, alias, rules):
        with self.db:
            self.db.execute("UPDATE profiles SET rules = ? WHERE alias = ?", (json.dumps(rules), alias))

    def remember(self, alias, snapshot):
        with self.db:
            result = self.db.execute(
                "INSERT OR IGNORE INTO offers(alias, lot_id, snapshot, category, pending) VALUES(?, ?, ?, ?, 1)",
                (alias, snapshot["lot"]["id"], json.dumps(snapshot, ensure_ascii=False),
                 snapshot["lot"].get("category", "telegram")),
            )
        return result.rowcount == 1

    def pending(self, alias, limit, category="telegram"):
        rows = self.db.execute(
            "SELECT snapshot FROM offers WHERE alias = ? AND category = ? AND pending = 1 "
            "ORDER BY created_at, lot_id LIMIT ?", (alias, category, limit),
        )
        return [json.loads(row["snapshot"]) for row in rows]

    def sent(self, alias, lot_id):
        with self.db:
            self.db.execute("UPDATE offers SET pending = 0 WHERE alias = ? AND lot_id = ?", (alias, lot_id))

    def history(self, alias, limit=10, category="telegram"):
        rows = self.db.execute(
            "SELECT snapshot FROM offers WHERE alias = ? AND category = ? ORDER BY created_at DESC, lot_id DESC LIMIT ?",
            (alias, category, limit),
        )
        return [json.loads(row["snapshot"]) for row in rows]

    def offer(self, alias, lot_id):
        row = self.db.execute(
            "SELECT snapshot FROM offers WHERE alias = ? AND lot_id = ?", (alias, lot_id),
        ).fetchone()
        return json.loads(row["snapshot"]) if row else None

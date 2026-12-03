import sqlite3
from contextlib import closing
from hashlib import scrypt
from pathlib import Path
from secrets import compare_digest, token_bytes


PasswordRecord = tuple[bytes, bytes]


class AdminPasswordStore:
    def __init__(self, path: Path):
        self.path = path

    @staticmethod
    def _read(connection: sqlite3.Connection) -> PasswordRecord | None:
        table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'admin_password'"
        ).fetchone()
        if table is None:
            return None
        return connection.execute("SELECT salt, digest FROM admin_password WHERE singleton = 1").fetchone()

    def read(self) -> PasswordRecord | None:
        try:
            with closing(sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True, timeout=10)) as connection:
                return self._read(connection)
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_CANTOPEN and not self.path.exists():
                return None
            raise

    @staticmethod
    def _digest(password: str, salt: bytes) -> bytes:
        return scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024 * 1024)

    def verify(self, password: str, record: PasswordRecord | None, initial_password: str) -> bool:
        if record is None:
            return bool(initial_password) and compare_digest(password.encode(), initial_password.encode())
        salt, digest = record
        return compare_digest(self._digest(password, salt), digest)

    def replace(self, previous: PasswordRecord | None, new_password: str) -> bool:
        salt = token_bytes(16)
        digest = self._digest(new_password, salt)
        with closing(sqlite3.connect(self.path, timeout=10)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._read(connection) != previous:
                return False
            connection.execute("""
                CREATE TABLE IF NOT EXISTS admin_password (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    salt BLOB NOT NULL,
                    digest BLOB NOT NULL
                )
            """)
            connection.execute("""
                INSERT INTO admin_password (singleton, salt, digest) VALUES (1, ?, ?)
                ON CONFLICT (singleton) DO UPDATE SET salt = excluded.salt, digest = excluded.digest
            """, (salt, digest))
        return True

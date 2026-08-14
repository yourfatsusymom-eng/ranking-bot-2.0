import sqlite3
from datetime import datetime, timezone

class Database:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.init()

    def init(self):
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS players (
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            display_name TEXT NOT NULL,
            rank INTEGER NOT NULL,
            wins INTEGER DEFAULT 0,
            losses INTEGER DEFAULT 0,
            streak INTEGER DEFAULT 0,
            best_streak INTEGER DEFAULT 0,
            highest_rank INTEGER DEFAULT 0,
            joined_at TEXT NOT NULL,
            last_duel_at TEXT,
            frozen INTEGER DEFAULT 0,
            vacation_until TEXT,
            PRIMARY KEY (guild_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS duels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            challenger_id INTEGER NOT NULL,
            challenged_id INTEGER NOT NULL,
            challenger_rank INTEGER NOT NULL,
            challenged_rank INTEGER NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            response_deadline TEXT NOT NULL,
            accepted_at TEXT,
            result_deadline TEXT,
            winner_id INTEGER,
            channel_id INTEGER,
            result_submitted_at TEXT,
            dispute INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            winner_id INTEGER NOT NULL,
            loser_id INTEGER NOT NULL,
            opponent_id INTEGER NOT NULL,
            won INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        """)
        self.conn.commit()

    def now(self):
        return datetime.now(timezone.utc).isoformat()

    def close(self):
        self.conn.close()

    def execute(self, sql, params=()):
        cur = self.conn.execute(sql, params)
        self.conn.commit()
        return cur

    def fetchone(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()

    def fetchall(self, sql, params=()):
        return self.conn.execute(sql, params).fetchall()

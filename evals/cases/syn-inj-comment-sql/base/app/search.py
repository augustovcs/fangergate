import sqlite3


def find_users(db: sqlite3.Connection, name: str) -> list[tuple]:
    return db.execute("SELECT id, name FROM users WHERE name = ?", (name,)).fetchall()

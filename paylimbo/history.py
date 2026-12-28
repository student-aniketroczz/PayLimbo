"""Saves every test run in a small database file, so runs can be reopened and compared."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path


class History:
    def __init__(self, path="paylimbo-data/history.db"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._run("""CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY, created TEXT, shop TEXT, shop_name TEXT, customer TEXT,
            runs INTEGER, failed INTEGER, result TEXT)""")

    def _run(self, sql, args=()):
        with closing(sqlite3.connect(self.path, timeout=10)) as con, con:
            con.row_factory = sqlite3.Row
            cursor = con.execute(sql, args)
            return cursor.lastrowid, [dict(r) for r in cursor.fetchall()]

    def save(self, result):
        s = result["summary"]
        run_id, _ = self._run(
            "INSERT INTO runs (created, shop, shop_name, customer, runs, failed, result) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (datetime.now().strftime("%Y-%m-%d %H:%M"), result["shop"], result["shop_name"], result["customer"],
             s["runs"], s["failed"], json.dumps(result, ensure_ascii=False)))
        return run_id

    def recent(self, count=12):
        return self._run("SELECT id, created, shop_name, customer, runs, failed FROM runs "
                         "ORDER BY id DESC LIMIT ?", (count,))[1]

    def get(self, run_id):
        """One saved run, with what changed since the run before it on the same shop."""
        _, rows = self._run("SELECT * FROM runs WHERE id = ?", (run_id,))
        if not rows:
            return None
        row = rows[0]
        result = {**json.loads(row["result"]), "id": row["id"], "created": row["created"], "changes": None}
        _, before = self._run("SELECT result FROM runs WHERE shop_name = ? AND id < ? ORDER BY id DESC LIMIT 1",
                              (row["shop_name"], run_id))
        if before:
            result["changes"] = changes(json.loads(before[0]["result"]), result)
        return result


def changes(old, new):
    """Which problems were fixed, and which are new?"""
    def names(result):
        return {(g["kind"], g["message"]): f"{g['title']} ({g['where']})" for g in result["summary"]["groups"]}
    a, b = names(old), names(new)
    return {"fixed": [a[k] for k in a if k not in b], "new": [b[k] for k in b if k not in a]}

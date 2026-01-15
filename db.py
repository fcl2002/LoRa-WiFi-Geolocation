import sqlite3
from typing import Optional, List, Dict

DB_PATH = "trajeto.db"

def _connect():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_database():
    conn = _connect()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,   -- ISO UTC: 2026-01-12T14:20:30.123456
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            aps_count INTEGER
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_positions_timestamp ON positions(timestamp)")
    conn.commit()
    conn.close()


def save_point(timestamp: str, lat: float, lon: float, aps_count: Optional[int] = None):
    conn = _connect()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO positions (timestamp, lat, lon, aps_count) VALUES (?, ?, ?, ?)",
        (timestamp, float(lat), float(lon), aps_count),
    )
    conn.commit()
    conn.close()


def get_points(
    start: Optional[str] = None,
    end: Optional[str] = None,
    limit: int = 2000
) -> List[Dict]:
    """
    - If start/end are None: returns the last 'limit' points (oldest -> newest).
    - If start/end are provided: returns points within the interval (ordered by timestamp).
    """
    limit = max(1, min(int(limit), 20000))

    conn = _connect()
    cur = conn.cursor()

    if start is None and end is None:
        cur.execute(
            "SELECT timestamp, lat, lon, aps_count FROM positions "
            "ORDER BY timestamp DESC LIMIT ?",
            (limit,)
        )
        rows = cur.fetchall()
        conn.close()
        # invertendo para ir do mais antigo -> mais novo (melhor pro polyline)
        rows = list(reversed(rows))
    else:
        # intervalos
        if start is None:
            start = "0000-01-01T00:00:00"
        if end is None:
            end = "9999-12-31T23:59:59"
        cur.execute(
            "SELECT timestamp, lat, lon, aps_count FROM positions "
            "WHERE timestamp >= ? AND timestamp <= ? "
            "ORDER BY timestamp ASC LIMIT ?",
            (start, end, limit)
        )
        rows = cur.fetchall()
        conn.close()

    return [
        {"timestamp": r["timestamp"], "lat": r["lat"], "lon": r["lon"], "aps_count": r["aps_count"]}
        for r in rows
    ]
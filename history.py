"""温湿度历史：一个 SQLite 文件。时间戳用设备上报的时间，同一次上报只会记一行。"""
import sqlite3
import threading
import time

KEEP_DAYS = 90
MIN_GAP = 240  # 同一个量两次记录至少隔多少秒：有人开着页面时读得勤，不用每次都记


class History:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS sample(did TEXT, kind TEXT, ts INTEGER, v REAL, PRIMARY KEY(did, kind, ts)) WITHOUT ROWID")
        self.last = {(d, k): ts for d, k, ts in self.db.execute("SELECT did, kind, max(ts) FROM sample GROUP BY did, kind")}
        self.pruned_at = 0

    def add(self, rows):
        """rows: [(did, "t" 温度 / "h" 湿度, 上报时间, 值)]"""
        with self.lock:
            new = []
            for did, kind, ts, v in rows:
                if ts and isinstance(v, (int, float)) and ts - self.last.get((did, kind), 0) >= MIN_GAP:
                    self.last[(did, kind)] = ts
                    new.append((did, kind, int(ts), v))
            if not new:
                return
            self.db.executemany("INSERT OR IGNORE INTO sample VALUES(?,?,?,?)", new)
            if time.time() - self.pruned_at > 86400:
                self.pruned_at = time.time()
                self.db.execute("DELETE FROM sample WHERE ts < ?", (int(time.time()) - KEEP_DAYS * 86400,))
            self.db.commit()

    def query(self, dids, hours, points):
        """→ {did: {"t": [[时间, 平均, 最低, 最高], …], "h": …}}，按时间等分成最多 points 段。"""
        now = int(time.time())
        since, step = now - int(hours * 3600), max(int(hours * 3600 / points), 1)
        out = {}
        with self.lock:
            rows = self.db.execute(
                f"SELECT did, kind, avg(ts), avg(v), min(v), max(v) FROM sample WHERE ts >= ? AND did IN ({','.join('?' * len(dids))}) "
                "GROUP BY did, kind, ts / ? ORDER BY 3", (since, *dids, step)).fetchall()
        for did, kind, ts, avg, lo, hi in rows:
            out.setdefault(did, {}).setdefault(kind, []).append([round(ts), round(avg, 2), lo, hi])
        return out

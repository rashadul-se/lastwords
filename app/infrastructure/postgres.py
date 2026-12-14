"""PostgreSQL repository: pooled connections, bulk ops, idempotent inserts."""
from base64 import b64decode
from contextlib import contextmanager
import pandas as pd
from psycopg2 import Binary
from psycopg2.pool import ThreadedConnectionPool
from psycopg2.extras import execute_values

SCHEMA = """
CREATE TABLE IF NOT EXISTS residents(
    id SERIAL PRIMARY KEY, name TEXT NOT NULL, age INT, room TEXT, conditions TEXT, diet TEXT);
ALTER TABLE residents ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'IN';
ALTER TABLE residents ADD COLUMN IF NOT EXISTS checkin_at TIMESTAMPTZ;
ALTER TABLE residents ADD COLUMN IF NOT EXISTS checkout_at TIMESTAMPTZ;
ALTER TABLE residents ADD COLUMN IF NOT EXISTS points INT DEFAULT 0;
ALTER TABLE residents ADD COLUMN IF NOT EXISTS photo_consent BOOLEAN DEFAULT FALSE;
ALTER TABLE residents ADD COLUMN IF NOT EXISTS last_zone TEXT;
ALTER TABLE residents ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMPTZ;
ALTER TABLE residents ADD COLUMN IF NOT EXISTS last_lat DOUBLE PRECISION;
ALTER TABLE residents ADD COLUMN IF NOT EXISTS last_lon DOUBLE PRECISION;
CREATE TABLE IF NOT EXISTS vitals(
    event_id TEXT PRIMARY KEY, resident_id INT REFERENCES residents(id), ts TIMESTAMPTZ NOT NULL,
    hr INT, temp REAL, spo2 INT, sleep_hrs REAL, steps INT, mood INT, fluids_ml INT);
CREATE INDEX IF NOT EXISTS ix_vitals_res_ts ON vitals(resident_id, ts DESC);
CREATE TABLE IF NOT EXISTS med_log(
    event_id TEXT PRIMARY KEY, resident_id INT REFERENCES residents(id), ts TIMESTAMPTZ NOT NULL,
    drug TEXT, status TEXT);
CREATE INDEX IF NOT EXISTS ix_med_res_ts ON med_log(resident_id, ts DESC);
CREATE TABLE IF NOT EXISTS stays(
    event_id TEXT PRIMARY KEY, resident_id INT REFERENCES residents(id),
    checkin_at TIMESTAMPTZ NOT NULL, checkout_at TIMESTAMPTZ, checkout_event_id TEXT);
CREATE INDEX IF NOT EXISTS ix_stays_res ON stays(resident_id, checkin_at DESC);
CREATE TABLE IF NOT EXISTS ledger(
    event_id TEXT PRIMARY KEY, resident_id INT REFERENCES residents(id), ts TIMESTAMPTZ NOT NULL,
    kind TEXT NOT NULL, category TEXT, description TEXT, amount NUMERIC(12,2) NOT NULL, receipt_no TEXT);
CREATE INDEX IF NOT EXISTS ix_ledger_ts ON ledger(ts DESC);
CREATE INDEX IF NOT EXISTS ix_ledger_res ON ledger(resident_id, ts DESC);
CREATE TABLE IF NOT EXISTS points_log(
    event_id TEXT PRIMARY KEY, resident_id INT REFERENCES residents(id), ts TIMESTAMPTZ NOT NULL,
    points INT NOT NULL, reason TEXT);
CREATE TABLE IF NOT EXISTS location_log(
    event_id TEXT PRIMARY KEY, resident_id INT REFERENCES residents(id), ts TIMESTAMPTZ NOT NULL,
    zone TEXT, lat DOUBLE PRECISION, lon DOUBLE PRECISION, accuracy REAL, source TEXT);
CREATE INDEX IF NOT EXISTS ix_loc_res_ts ON location_log(resident_id, ts DESC);
CREATE TABLE IF NOT EXISTS photo_log(
    event_id TEXT PRIMARY KEY, resident_id INT REFERENCES residents(id), ts TIMESTAMPTZ NOT NULL,
    zone TEXT, lat DOUBLE PRECISION, lon DOUBLE PRECISION, caption TEXT, mime TEXT,
    image BYTEA NOT NULL, thumb BYTEA NOT NULL);
CREATE INDEX IF NOT EXISTS ix_photo_res_ts ON photo_log(resident_id, ts DESC);
"""

_COLS = {
    "vitals": ("event_id", "resident_id", "ts", "hr", "temp", "spo2", "sleep_hrs", "steps", "mood", "fluids_ml"),
    "med_log": ("event_id", "resident_id", "ts", "drug", "status"),
    "ledger": ("event_id", "resident_id", "ts", "kind", "category", "description", "amount", "receipt_no"),
    "stays": ("event_id", "resident_id", "checkin_at", "checkout_at"),
    "points_log": ("event_id", "resident_id", "ts", "points", "reason"),
    "location_log": ("event_id", "resident_id", "ts", "zone", "lat", "lon", "accuracy", "source"),
}


class PostgresRepository:
    def __init__(self, dsn: str, minconn: int, maxconn: int):
        self._pool = ThreadedConnectionPool(minconn, maxconn, dsn)

    @contextmanager
    def _conn(self):
        conn = self._pool.getconn()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            self._pool.putconn(conn)

    # ---- housekeeping ----
    def init_schema(self) -> None:
        with self._conn() as c, c.cursor() as cur:
            cur.execute(SCHEMA)

    def ping(self) -> bool:
        try:
            with self._conn() as c, c.cursor() as cur:
                cur.execute("SELECT 1")
            return True
        except Exception:
            return False

    def counts(self) -> tuple[int, int]:
        with self._conn() as c, c.cursor() as cur:
            cur.execute("SELECT COUNT(*), COUNT(*) FILTER (WHERE status='IN') FROM residents")
            return cur.fetchone()

    def count_residents(self) -> int:
        return self.counts()[0]

    # ---- residents ----
    def insert_residents(self, rows: list[tuple]) -> None:     # seed only (photo_consent = TRUE)
        with self._conn() as c, c.cursor() as cur:
            execute_values(cur, "INSERT INTO residents(name,age,room,conditions,diet,status,checkin_at,points,"
                                "photo_consent) VALUES %s", rows, template="(%s,%s,%s,%s,%s,%s,%s,%s,TRUE)")

    def add_resident(self, name, age, room, conditions, diet, photo_consent=False) -> int:
        with self._conn() as c, c.cursor() as cur:
            cur.execute("INSERT INTO residents(name,age,room,conditions,diet,status,points,photo_consent) "
                        "VALUES(%s,%s,%s,%s,%s,'OUT',0,%s) RETURNING id",
                        (name, age, room, conditions, diet, photo_consent))
            return cur.fetchone()[0]

    def get_resident(self, rid: int) -> dict | None:
        with self._conn() as c, c.cursor() as cur:
            cur.execute("SELECT * FROM residents WHERE id=%s", (rid,))
            row = cur.fetchone()
            return dict(zip([d[0] for d in cur.description], row)) if row else None

    def list_residents(self, search: str, offset: int, limit: int) -> pd.DataFrame:
        with self._conn() as c:
            return pd.read_sql(
                "SELECT * FROM residents WHERE name ILIKE %s OR room ILIKE %s ORDER BY id OFFSET %s LIMIT %s",
                c, params=(f"%{search}%", f"%{search}%", offset, limit))

    def set_photo_consent(self, rid: int, flag: bool) -> None:
        with self._conn() as c, c.cursor() as cur:
            cur.execute("UPDATE residents SET photo_consent=%s WHERE id=%s", (flag, rid))

    # ---- bulk + idempotent event application ----
    def bulk_insert(self, table: str, rows: list[dict]) -> None:
        cols = _COLS[table]          # whitelist: table name never comes from user input
        data = [tuple(r.get(c) for c in cols) for r in rows]
        with self._conn() as c, c.cursor() as cur:
            execute_values(cur, f"INSERT INTO {table}({','.join(cols)}) VALUES %s "
                                f"ON CONFLICT (event_id) DO NOTHING", data, page_size=1000)

    def apply_stays(self, rows: list[dict]) -> None:
        with self._conn() as c, c.cursor() as cur:
            for r in rows:
                rid, ts, eid = r["resident_id"], r["ts"], r["event_id"]
                if r["action"] == "IN":
                    cur.execute("SELECT 1 FROM stays WHERE resident_id=%s AND checkout_at IS NULL", (rid,))
                    if cur.fetchone():
                        continue
                    cur.execute("INSERT INTO stays(event_id,resident_id,checkin_at) VALUES(%s,%s,%s) "
                                "ON CONFLICT DO NOTHING", (eid, rid, ts))
                    if cur.rowcount:
                        cur.execute("UPDATE residents SET status='IN', checkin_at=%s, checkout_at=NULL "
                                    "WHERE id=%s", (ts, rid))
                else:
                    cur.execute("SELECT 1 FROM stays WHERE checkout_event_id=%s", (eid,))
                    if cur.fetchone():
                        continue                      # replay guard
                    cur.execute("UPDATE stays SET checkout_at=%s, checkout_event_id=%s WHERE event_id=("
                                "SELECT event_id FROM stays WHERE resident_id=%s AND checkout_at IS NULL "
                                "ORDER BY checkin_at DESC LIMIT 1)", (ts, eid, rid))
                    if cur.rowcount:
                        cur.execute("UPDATE residents SET status='OUT', checkout_at=%s WHERE id=%s", (ts, rid))

    def apply_points(self, rows: list[dict]) -> None:
        with self._conn() as c, c.cursor() as cur:
            for r in rows:
                cur.execute("INSERT INTO points_log(event_id,resident_id,ts,points,reason) "
                            "VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                            (r["event_id"], r["resident_id"], r["ts"], r["points"], r["reason"]))
                if cur.rowcount:
                    cur.execute("UPDATE residents SET points=GREATEST(0, COALESCE(points,0)+%s) WHERE id=%s",
                                (r["points"], r["resident_id"]))

    def apply_locations(self, rows: list[dict]) -> None:
        self.bulk_insert("location_log", rows)
        with self._conn() as c, c.cursor() as cur:      # latest fix per resident; ignores out-of-order replays
            cur.execute(
                "UPDATE residents r SET last_zone=v.zone, last_seen_at=v.ts, last_lat=v.lat, last_lon=v.lon "
                "FROM (SELECT DISTINCT ON (resident_id) resident_id, zone, ts, lat, lon FROM location_log "
                "WHERE event_id = ANY(%s) ORDER BY resident_id, ts DESC) v "
                "WHERE r.id=v.resident_id AND (r.last_seen_at IS NULL OR r.last_seen_at <= v.ts)",
                ([r["event_id"] for r in rows],))

    def insert_photos(self, rows: list[dict]) -> None:
        data = [(r["event_id"], r["resident_id"], r["ts"], r["zone"], r["lat"], r["lon"], r["caption"],
                 r["mime"], Binary(b64decode(r["image_b64"])), Binary(b64decode(r["thumb_b64"]))) for r in rows]
        with self._conn() as c, c.cursor() as cur:
            execute_values(cur, "INSERT INTO photo_log(event_id,resident_id,ts,zone,lat,lon,caption,mime,image,thumb) "
                                "VALUES %s ON CONFLICT (event_id) DO NOTHING", data)

    # ---- reads ----
    def vitals_window(self, days: int) -> pd.DataFrame:
        with self._conn() as c:
            return pd.read_sql(
                "SELECT resident_id, ts, hr, temp, spo2, sleep_hrs, steps, mood, fluids_ml "
                "FROM vitals WHERE ts > now() - make_interval(days => %s)", c, params=(days,),
                parse_dates=["ts"])

    def resident_history(self, rid: int) -> dict[str, pd.DataFrame]:
        q = {"vitals": "SELECT ts,hr,temp,spo2,sleep_hrs,steps,mood,fluids_ml FROM vitals "
                       "WHERE resident_id=%s ORDER BY ts",
             "meds": "SELECT ts,drug,status FROM med_log WHERE resident_id=%s ORDER BY ts DESC LIMIT 50",
             "stays": "SELECT checkin_at,checkout_at FROM stays WHERE resident_id=%s ORDER BY checkin_at DESC",
             "points": "SELECT ts,points,reason FROM points_log WHERE resident_id=%s ORDER BY ts DESC LIMIT 50",
             "locations": "SELECT ts,zone,source FROM location_log WHERE resident_id=%s ORDER BY ts DESC LIMIT 50"}
        with self._conn() as c:
            out = {k: pd.read_sql(sql, c, params=(rid,)) for k, sql in q.items()}
        out["vitals"]["ts"] = pd.to_datetime(out["vitals"]["ts"])
        return out

    def recent_stays(self, limit: int) -> pd.DataFrame:
        with self._conn() as c:
            return pd.read_sql(
                "SELECT s.resident_id, r.name, s.checkin_at, s.checkout_at FROM stays s "
                "JOIN residents r ON r.id=s.resident_id "
                "ORDER BY GREATEST(s.checkin_at, COALESCE(s.checkout_at, s.checkin_at)) DESC LIMIT %s",
                c, params=(limit,))

    def ledger(self, rid: int | None, start, end) -> pd.DataFrame:
        sql = ("SELECT ts,receipt_no,resident_id,kind,category,description,amount FROM ledger "
               "WHERE ts >= %s AND ts < %s")
        params: list = [start, end]
        if rid:
            sql += " AND resident_id=%s"
            params.append(rid)
        with self._conn() as c:
            df = pd.read_sql(sql + " ORDER BY ts DESC LIMIT 5000", c, params=params, parse_dates=["ts"])
        df["amount"] = df["amount"].astype(float)
        return df

    def finance_summary(self, start, end) -> pd.DataFrame:
        with self._conn() as c:
            df = pd.read_sql("SELECT kind, category, SUM(amount) AS total, COUNT(*) AS entries FROM ledger "
                             "WHERE ts >= %s AND ts < %s GROUP BY kind, category ORDER BY kind, total DESC",
                             c, params=(start, end))
        df["total"] = df["total"].astype(float)
        return df

    # ---- location tracking ----
    def in_house_ids(self, limit: int) -> list[int]:
        with self._conn() as c, c.cursor() as cur:
            cur.execute("SELECT id FROM residents WHERE status='IN' ORDER BY random() LIMIT %s", (limit,))
            return [r[0] for r in cur.fetchall()]

    def occupancy(self) -> pd.DataFrame:
        with self._conn() as c:
            return pd.read_sql("SELECT COALESCE(last_zone,'Unknown') AS zone, COUNT(*) AS residents "
                               "FROM residents WHERE status='IN' GROUP BY 1 ORDER BY 2 DESC", c)

    def live_positions(self) -> pd.DataFrame:
        with self._conn() as c:
            return pd.read_sql("SELECT id, name, last_zone AS zone, last_lat AS lat, last_lon AS lon, "
                               "last_seen_at FROM residents WHERE status='IN' AND last_lat IS NOT NULL", c)

    def location_alerts(self, restricted: list[str], stale_minutes: int) -> pd.DataFrame:
        with self._conn() as c:
            return pd.read_sql(
                "SELECT id, name, conditions, last_zone, last_seen_at, "
                "CASE WHEN COALESCE(last_zone,'') = ANY(%(r)s) THEN 'In restricted area' "
                "WHEN last_seen_at IS NULL THEN 'Never located' "
                "ELSE 'Not seen for ' || ROUND(EXTRACT(EPOCH FROM now()-last_seen_at)/60) || ' min' END AS reason "
                "FROM residents WHERE status='IN' AND (COALESCE(last_zone,'') = ANY(%(r)s) "
                "OR last_seen_at IS NULL OR last_seen_at < now() - make_interval(mins => %(m)s)) "
                "ORDER BY (COALESCE(last_zone,'') = ANY(%(r)s)) DESC, last_seen_at NULLS FIRST LIMIT 200",
                c, params={"r": restricted, "m": stale_minutes})

    # ---- photos ----
    def photos(self, rid: int | None, zone: str | None, limit: int) -> list[dict]:
        sql, params = "SELECT event_id,resident_id,ts,zone,lat,lon,caption,thumb FROM photo_log WHERE TRUE", []
        if rid:
            sql += " AND resident_id=%s"; params.append(rid)
        if zone:
            sql += " AND zone=%s"; params.append(zone)
        with self._conn() as c, c.cursor() as cur:
            cur.execute(sql + " ORDER BY ts DESC LIMIT %s", params + [limit])
            cols = [d[0] for d in cur.description]
            return [{**dict(zip(cols, r)), "thumb": bytes(r[-1])} for r in cur.fetchall()]

    def photo_full(self, event_id: str) -> bytes | None:
        with self._conn() as c, c.cursor() as cur:
            cur.execute("SELECT image FROM photo_log WHERE event_id=%s", (event_id,))
            r = cur.fetchone()
            return bytes(r[0]) if r else None

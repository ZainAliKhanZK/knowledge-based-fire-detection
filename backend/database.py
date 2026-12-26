import csv
import sqlite3
import json
from datetime import datetime
from pathlib import Path

DB_NAME = "fire_guard.db"
KRR_CSV_LOG = "krr_events.csv"

def init_db():
    """Initialize the database and create tables if they don't exist."""
    conn = sqlite3.connect(DB_NAME)
    # Keep camera/event/settings writes available while an export holds a read
    # snapshot. WAL is persistent, additive and preserves existing records.
    conn.execute('PRAGMA journal_mode=WAL')
    cursor = conn.cursor()
    
    # Create events table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        type TEXT NOT NULL,
        confidence REAL NOT NULL,
        snapshot_path TEXT,
        camera_id INTEGER,
        camera_name TEXT,
        alert_level TEXT,
        zone TEXT,
        rules_fired TEXT,
        reason TEXT,
        facts TEXT,
        user_reply TEXT
    )
    ''')

    # Create cameras table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS cameras (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        source TEXT NOT NULL,
        is_active INTEGER DEFAULT 1,
        created_at TEXT NOT NULL,
        roi TEXT NOT NULL DEFAULT '[]'
    )
    ''')

    # Create settings table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )
    ''')
    
    # Existing installations keep their data while gaining the new columns.
    event_columns = {row[1] for row in cursor.execute('PRAGMA table_info(events)')}
    for column, declaration in (
        ("camera_id", "INTEGER"),
        ("camera_name", "TEXT"),
        ("alert_level", "TEXT"),
        ("zone", "TEXT"),
        ("rules_fired", "TEXT"),
        ("reason", "TEXT"),
        ("facts", "TEXT"),
        ("user_reply", "TEXT"),
    ):
        if column not in event_columns:
            cursor.execute(f'ALTER TABLE events ADD COLUMN {column} {declaration}')
    camera_columns = {row[1] for row in cursor.execute('PRAGMA table_info(cameras)')}
    if "roi" not in camera_columns:
        cursor.execute("ALTER TABLE cameras ADD COLUMN roi TEXT NOT NULL DEFAULT '[]'")
    cursor.execute('CREATE INDEX IF NOT EXISTS events_timestamp_idx ON events(timestamp)')
    cursor.execute('CREATE INDEX IF NOT EXISTS events_camera_idx ON events(camera_id)')
    conn.commit()

    # Seed default camera if empty
    cursor.execute('SELECT COUNT(*) FROM cameras')
    if cursor.fetchone()[0] == 0:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute('''
        INSERT INTO cameras (name, source, is_active, created_at)
        VALUES (?, ?, ?, ?)
        ''', ("Camera 1", "0", 1, now_str))
        conn.commit()
    
    # Migrate existing camera names from Turkish to English
    cursor.execute("UPDATE cameras SET name = 'Camera 1' WHERE name = 'Kamera 1'")
    conn.commit()

    # Seed default AI settings if not exist
    default_settings = {
        "ai_confidence_threshold": "0.25",
        "ai_fire_confidence_threshold": "",
        "ai_smoke_confidence_threshold": "",
        "ai_iou_threshold": "0.45",
        "ai_persistence_frames": "2",
        "ai_cooldown_seconds": "5",
        "alarm_sound_enabled": "true",
        "email_enabled": "false",
        "telegram_enabled": "false"
    }
    for key, val in default_settings.items():
        cursor.execute('SELECT COUNT(*) FROM settings WHERE key = ?', (key,))
        if cursor.fetchone()[0] == 0:
            cursor.execute('INSERT INTO settings (key, value) VALUES (?, ?)', (key, val))
            conn.commit()

    conn.close()
    print(f"Database {DB_NAME} initialized.")

def append_krr_csv_log(event):
    """Append each KRR decision to a CSV audit log (report Section 5.8)."""
    csv_path = Path(KRR_CSV_LOG)
    write_header = not csv_path.exists()
    fieldnames = ["id", "timestamp", "camera_name", "type", "alert_level", "zone", "rules_fired", "reason", "facts", "user_reply"]
    with csv_path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        if write_header:
            writer.writeheader()
        writer.writerow({
            "id": event.get("id", ""),
            "timestamp": event.get("timestamp", ""),
            "camera_name": event.get("camera_name", ""),
            "type": event.get("type", ""),
            "alert_level": event.get("alert_level", ""),
            "zone": event.get("zone", ""),
            "rules_fired": json.dumps(event.get("rules_fired") or []),
            "reason": event.get("reason", ""),
            "facts": json.dumps(event.get("facts") or {}),
            "user_reply": event.get("user_reply") or "",
        })


def add_event(
    type,
    confidence,
    snapshot_path=None,
    camera_id=None,
    camera_name=None,
    alert_level=None,
    zone=None,
    rules_fired=None,
    reason=None,
    facts=None,
    user_reply=None,
):
    """Add a new event (with optional KRR reasoning metadata) to the database."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rules_json = json.dumps(rules_fired) if rules_fired is not None else None
    facts_json = json.dumps(facts) if facts is not None else None
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()

    cursor.execute('''
    INSERT INTO events (
        timestamp, type, confidence, snapshot_path, camera_id, camera_name,
        alert_level, zone, rules_fired, reason, facts, user_reply
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        timestamp, str(type).strip().lower(), confidence, snapshot_path,
        camera_id, camera_name, alert_level, zone, rules_json, reason, facts_json, user_reply,
    ))

    conn.commit()
    event_id = cursor.lastrowid
    conn.close()
    try:
        if alert_level:
            append_krr_csv_log({
                "id": event_id,
                "timestamp": timestamp,
                "camera_name": camera_name,
                "type": str(type).strip().lower(),
                "alert_level": alert_level,
                "zone": zone,
                "rules_fired": rules_fired,
                "reason": reason,
                "facts": facts,
                "user_reply": user_reply,
            })
    except OSError:
        pass
    return event_id, timestamp


def set_event_reply(event_id, reply):
    """Persist user Confirm / False Alarm feedback on a logged event."""
    if reply not in ("confirm", "false_alarm"):
        raise ValueError("reply must be 'confirm' or 'false_alarm'")
    conn = sqlite3.connect(DB_NAME)
    try:
        cursor = conn.execute('UPDATE events SET user_reply = ? WHERE id = ?', (reply, event_id))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()

def get_recent_events(limit=50):
    """Get the most recent events."""
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row # Access columns by name
    cursor = conn.cursor()
    
    cursor.execute('''
    SELECT * FROM events ORDER BY id DESC LIMIT ?
    ''', (limit,))
    
    rows = cursor.fetchall()
    events = [_event_dict(row) for row in rows]
    conn.close()
    return events

def get_daily_stats(days=7):
    """Get event counts for the last N days."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    
    # Query to count events per day
    cursor.execute('''
    SELECT SUBSTR(timestamp, 1, 10) as date, COUNT(*) as count 
    FROM events 
    WHERE timestamp >= date('now', ?) 
    GROUP BY date 
    ORDER BY date ASC
    ''', (f'-{days} days',))
    
    rows = cursor.fetchall()
    stats = [{"date": row[0], "count": row[1]} for row in rows]
    conn.close()
    return stats

def _event_dict(row):
    event = dict(row)
    event["type"] = str(event["type"]).strip().lower()
    raw_rules = event.get("rules_fired")
    if isinstance(raw_rules, str) and raw_rules:
        try:
            event["rules_fired"] = json.loads(raw_rules)
        except (TypeError, ValueError):
            event["rules_fired"] = []
    elif not raw_rules:
        event["rules_fired"] = []
    raw_facts = event.get("facts")
    if isinstance(raw_facts, str) and raw_facts:
        try:
            event["facts"] = json.loads(raw_facts)
        except (TypeError, ValueError):
            event["facts"] = {}
    elif not raw_facts:
        event["facts"] = {}
    return event


def _event_filter(event_type=None, camera_id=None, start_date=None, end_date=None,
                  min_confidence=None):
    clauses, values = [], []
    if event_type:
        clauses.append('LOWER(TRIM(type)) = ?')
        values.append(event_type.lower())
    if camera_id is not None:
        clauses.append('camera_id = ?')
        values.append(camera_id)
    if start_date:
        clauses.append('timestamp >= ?')
        values.append(start_date)
    if end_date:
        clauses.append('SUBSTR(timestamp, 1, 10) <= ?')
        values.append(end_date)
    if min_confidence is not None:
        clauses.append('confidence >= ?')
        values.append(min_confidence)
    return (' WHERE ' + ' AND '.join(clauses) if clauses else ''), values


def get_all_events(limit=100, offset=0, **filters):
    """Get all events with pagination."""
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    where, values = _event_filter(**filters)
    cursor.execute('SELECT * FROM events' + where + ' ORDER BY id DESC LIMIT ? OFFSET ?',
                   values + [limit, offset])
    
    rows = cursor.fetchall()
    events = [_event_dict(row) for row in rows]
    conn.close()
    return events


def count_events(**filters):
    where, values = _event_filter(**filters)
    conn = sqlite3.connect(DB_NAME)
    try:
        return conn.execute('SELECT COUNT(*) FROM events' + where, values).fetchone()[0]
    finally:
        conn.close()


def iter_events(batch_size=200, **filters):
    """Read an export with bounded memory and a consistent SQLite snapshot."""
    where, values = _event_filter(**filters)
    # StreamingResponse advances the generator sequentially in a worker pool;
    # subsequent batches may be requested by a different worker thread.
    conn = sqlite3.connect(DB_NAME, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        cursor = conn.execute('SELECT * FROM events' + where + ' ORDER BY id DESC', values)
        while True:
            rows = cursor.fetchmany(batch_size)
            if not rows:
                break
            for row in rows:
                yield _event_dict(row)
    finally:
        conn.close()

# Settings Handling
def get_setting(key, default=None):
    """Get a setting value by key."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    
    # Create valid table if not exists (lazy init for settings)
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )
    ''')
    
    cursor.execute('SELECT value FROM settings WHERE key = ?', (key,))
    row = cursor.fetchone()
    conn.close()
    
    return row[0] if row else default

def set_setting(key, value):
    """Set a setting value."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )
    ''')
    
    cursor.execute('''
    INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)
    ''', (key, value))
    
    conn.commit()
    conn.close()

def get_all_settings():
    """Get all settings as a dictionary."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )
    ''')
    
    cursor.execute('SELECT key, value FROM settings')
    rows = cursor.fetchall()
    conn.close()
    
    return {row[0]: row[1] for row in rows}

# Camera Management Database Helpers
def add_db_camera(name, source, is_active=1):
    """Add a new camera to the database."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''
    INSERT INTO cameras (name, source, is_active, created_at)
    VALUES (?, ?, ?, ?)
    ''', (name, source, is_active, now_str))
    conn.commit()
    cam_id = cursor.lastrowid
    conn.close()
    return cam_id

def delete_db_camera(camera_id):
    """Delete a camera from the database by ID."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('DELETE FROM cameras WHERE id = ?', (camera_id,))
    conn.commit()
    conn.close()
    return True

def get_all_db_cameras():
    """Get all cameras from the database."""
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM cameras ORDER BY id ASC')
    rows = cursor.fetchall()
    cameras = []
    for row in rows:
        camera = dict(row)
        try:
            camera["roi"] = json.loads(camera["roi"] or "[]")
        except (TypeError, ValueError):
            camera["roi"] = []
        cameras.append(camera)
    conn.close()
    return cameras

def set_db_camera_status(camera_id, is_active):
    """Enable or disable a camera in the database."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('UPDATE cameras SET is_active = ? WHERE id = ?', (int(is_active), camera_id))
    conn.commit()
    conn.close()
    return True


def set_db_camera_roi(camera_id, points):
    """Persist normalized polygon points; an empty list means the full frame."""
    conn = sqlite3.connect(DB_NAME)
    try:
        cursor = conn.execute('UPDATE cameras SET roi = ? WHERE id = ?',
                              (json.dumps(points, allow_nan=False), camera_id))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


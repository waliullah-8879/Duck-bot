"""SQLite database for tracking topics, clips, and published videos to prevent repetition."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3

DB_PATH = Path(os.getenv("DUCKBOT_DB", str(Path(__file__).parent / "duckbot.db")))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).replace(microsecond=0).isoformat()


def normalize_species(topic_or_species: str) -> str:
    return topic_or_species.split(":", 1)[0].strip().casefold()


def hash_text(text: str) -> str:
    normalized = " ".join(text.split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def compute_video_signature(species: str, clip_ids: list[int], narration_hash: str) -> str:
    ordered_clips = ",".join(str(cid) for cid in sorted(clip_ids))
    payload = f"{normalize_species(species)}|{ordered_clips}|{narration_hash}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@contextmanager
def _connect(db_path: Path | None = None):
    path = Path(db_path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=DELETE;")
        conn.execute("PRAGMA foreign_keys=ON;")
        _init_schema(conn)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS topic_history (
            species_key TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '',
            times_posted INTEGER NOT NULL DEFAULT 0,
            last_posted_at TEXT,
            no_footage_count INTEGER NOT NULL DEFAULT 0,
            cooldown_until TEXT
        );

        CREATE TABLE IF NOT EXISTS used_clips (
            clip_id INTEGER PRIMARY KEY,
            species_key TEXT NOT NULL,
            clip_url TEXT,
            duration_sec INTEGER DEFAULT 0,
            times_used INTEGER NOT NULL DEFAULT 0,
            first_used_at TEXT,
            last_used_at TEXT
        );

        CREATE TABLE IF NOT EXISTS published_videos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            species_key TEXT NOT NULL,
            category TEXT NOT NULL,
            topic TEXT NOT NULL,
            title TEXT NOT NULL,
            narration_hash TEXT NOT NULL,
            template_idx INTEGER,
            clip_ids_json TEXT NOT NULL,
            video_signature TEXT NOT NULL,
            audio_mode TEXT NOT NULL DEFAULT 'voice',
            duration_sec REAL DEFAULT 0.0,
            fb_post_id TEXT,
            published_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_used_clips_species
            ON used_clips(species_key, times_used, last_used_at);
        CREATE INDEX IF NOT EXISTS idx_published_videos_species
            ON published_videos(species_key, published_at);
        CREATE INDEX IF NOT EXISTS idx_published_videos_sig
            ON published_videos(video_signature);
        """
    )


def seed_from_history(used_items: list[str], species_category_map: dict[str, tuple[str, str]], db_path: Path | None = None) -> None:
    """One-time migration: seed topic_history from legacy history.json preserving relative order."""
    if not used_items:
        return
    with _connect(db_path) as conn:
        count = conn.execute("SELECT COUNT(*) FROM topic_history").fetchone()[0]
        if count > 0:
            return
        base_time = _utc_now() - timedelta(days=max(len(used_items), 1))
        for idx, item in enumerate(used_items):
            key = normalize_species(item)
            display, category = species_category_map.get(key, (item.split(":", 1)[0].strip(), ""))
            posted_at = _iso(base_time + timedelta(hours=12 * idx))
            conn.execute(
                """
                INSERT OR IGNORE INTO topic_history
                    (species_key, display_name, category, times_posted, last_posted_at)
                VALUES (?, ?, ?, 1, ?)
                """,
                (key, display, category, posted_at),
            )


def get_species_stats(db_path: Path | None = None) -> dict[str, dict]:
    """Return {species_key: {times_posted, last_posted_at, no_footage_count, cooldown_until}}."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT species_key, display_name, category, times_posted,
                   last_posted_at, no_footage_count, cooldown_until
            FROM topic_history
            """
        ).fetchall()
        return {row["species_key"]: dict(row) for row in rows}


def get_cooldown_species(now: datetime | None = None, db_path: Path | None = None) -> set[str]:
    """Return species keys currently in no-footage cooldown."""
    now_iso = _iso(now)
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT species_key FROM topic_history WHERE cooldown_until IS NOT NULL AND cooldown_until > ?",
            (now_iso,),
        ).fetchall()
        return {row["species_key"] for row in rows}


def record_no_footage(
    species: str,
    category: str = "",
    cooldown_days: int = 14,
    db_path: Path | None = None,
) -> None:
    """Put a species into cooldown when Pixabay returns 0 matching clips."""
    key = normalize_species(species)
    display = species.split(":", 1)[0].strip()
    cooldown_until = _iso(_utc_now() + timedelta(days=cooldown_days))
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO topic_history
                (species_key, display_name, category, times_posted, no_footage_count, cooldown_until)
            VALUES (?, ?, ?, 0, 1, ?)
            ON CONFLICT(species_key) DO UPDATE SET
                no_footage_count = topic_history.no_footage_count + 1,
                cooldown_until = excluded.cooldown_until,
                category = CASE WHEN excluded.category != '' THEN excluded.category ELSE topic_history.category END
            """,
            (key, display, category, cooldown_until),
        )


def get_clip_usage(clip_ids: list[int], db_path: Path | None = None) -> dict[int, tuple[int, str]]:
    """Return {clip_id: (times_used, last_used_at)} for the given Pixabay clip IDs."""
    if not clip_ids:
        return {}
    placeholders = ",".join("?" for _ in clip_ids)
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT clip_id, times_used, COALESCE(last_used_at, '') AS last_used_at FROM used_clips WHERE clip_id IN ({placeholders})",
            [int(cid) for cid in clip_ids],
        ).fetchall()
        return {int(row["clip_id"]): (int(row["times_used"]), row["last_used_at"]) for row in rows}


def get_recent_template_indices(species: str, global_limit: int = 5, db_path: Path | None = None) -> tuple[set[int], set[int]]:
    """Return (used_for_species, used_globally_recently) template indices."""
    key = normalize_species(species)
    with _connect(db_path) as conn:
        sp_rows = conn.execute(
            "SELECT template_idx FROM published_videos WHERE species_key = ? AND template_idx IS NOT NULL AND template_idx >= 0",
            (key,),
        ).fetchall()
        gl_rows = conn.execute(
            "SELECT template_idx FROM published_videos WHERE template_idx IS NOT NULL AND template_idx >= 0 ORDER BY id DESC LIMIT ?",
            (global_limit,),
        ).fetchall()
        return (
            {int(r["template_idx"]) for r in sp_rows},
            {int(r["template_idx"]) for r in gl_rows},
        )


def get_recent_titles_for_species(species: str, limit: int = 5, db_path: Path | None = None) -> list[str]:
    key = normalize_species(species)
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT title FROM published_videos WHERE species_key = ? ORDER BY id DESC LIMIT ?",
            (key, limit),
        ).fetchall()
        return [row["title"] for row in rows]


def has_narration_hash(narration_hash: str, db_path: Path | None = None) -> bool:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM published_videos WHERE narration_hash = ? LIMIT 1",
            (narration_hash,),
        ).fetchone()
        return row is not None


def has_video_signature(video_signature: str, db_path: Path | None = None) -> bool:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM published_videos WHERE video_signature = ? LIMIT 1",
            (video_signature,),
        ).fetchone()
        return row is not None


def record_published_video(
    *,
    species: str,
    category: str,
    topic: str,
    title: str,
    narration: str,
    template_idx: int | None,
    clip_records: list[dict],
    audio_mode: str,
    duration_sec: float = 0.0,
    fb_post_id: str | None = None,
    db_path: Path | None = None,
) -> str:
    """Record a published video, clip usages, and topic history in one atomic transaction."""
    key = normalize_species(species)
    display = species.split(":", 1)[0].strip()
    now_iso = _iso()
    narration_h = hash_text(narration)
    clip_ids = [int(c["id"]) for c in clip_records if c.get("id") is not None]
    sig = compute_video_signature(key, clip_ids, narration_h)

    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO published_videos (
                species_key, category, topic, title, narration_hash, template_idx,
                clip_ids_json, video_signature, audio_mode, duration_sec, fb_post_id, published_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                key, category, topic, title, narration_h, template_idx,
                json.dumps(clip_ids), sig, audio_mode, float(duration_sec), fb_post_id, now_iso,
            ),
        )

        for clip in clip_records:
            cid = clip.get("id")
            if cid is None:
                continue
            conn.execute(
                """
                INSERT INTO used_clips
                    (clip_id, species_key, clip_url, duration_sec, times_used, first_used_at, last_used_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(clip_id) DO UPDATE SET
                    times_used = used_clips.times_used + 1,
                    last_used_at = excluded.last_used_at,
                    clip_url = COALESCE(excluded.clip_url, used_clips.clip_url)
                """,
                (int(cid), key, clip.get("url"), int(clip.get("duration") or 0), now_iso, now_iso),
            )

        conn.execute(
            """
            INSERT INTO topic_history
                (species_key, display_name, category, times_posted, last_posted_at, no_footage_count, cooldown_until)
            VALUES (?, ?, ?, 1, ?, 0, NULL)
            ON CONFLICT(species_key) DO UPDATE SET
                display_name = excluded.display_name,
                category = CASE WHEN excluded.category != '' THEN excluded.category ELSE topic_history.category END,
                times_posted = topic_history.times_posted + 1,
                last_posted_at = excluded.last_posted_at,
                no_footage_count = 0,
                cooldown_until = NULL
            """,
            (key, display, category, now_iso),
        )

    return sig

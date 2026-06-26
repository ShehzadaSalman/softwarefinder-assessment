from datetime import datetime, timezone
from typing import Optional

import aiosqlite

from .config import settings
from .models import Utterance


class TranscriptStore:
    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or settings.db_path

    async def initialize(self) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS calls (
                    call_id   TEXT PRIMARY KEY,
                    start_time TEXT,
                    duration_ms INTEGER,
                    created_at TEXT
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS utterances (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    call_id    TEXT REFERENCES calls(call_id),
                    speaker    TEXT,
                    text       TEXT,
                    start_ms   INTEGER,
                    end_ms     INTEGER,
                    interrupted BOOLEAN
                )
            """)
            await db.commit()

    async def create_call(self, call_id: str, start_time: datetime) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT OR IGNORE INTO calls (call_id, start_time, duration_ms, created_at) "
                "VALUES (?, ?, NULL, ?)",
                (call_id, start_time.isoformat(), datetime.now(timezone.utc).isoformat()),
            )
            await db.commit()

    async def upsert_utterance(self, call_id: str, utterance: Utterance) -> None:
        """Insert or update an utterance matched by (call_id, speaker, start_ms)."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT id FROM utterances WHERE call_id=? AND speaker=? AND start_ms=?",
                (call_id, utterance.speaker, utterance.start_ms),
            )
            row = await cursor.fetchone()
            if row:
                await db.execute(
                    "UPDATE utterances SET text=?, end_ms=?, interrupted=? WHERE id=?",
                    (utterance.text, utterance.end_ms, utterance.interrupted, row[0]),
                )
            else:
                await db.execute(
                    "INSERT INTO utterances (call_id, speaker, text, start_ms, end_ms, interrupted) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        call_id,
                        utterance.speaker,
                        utterance.text,
                        utterance.start_ms,
                        utterance.end_ms,
                        utterance.interrupted,
                    ),
                )
            await db.commit()

    async def finalize_call(self, call_id: str, duration_ms: int) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE calls SET duration_ms=? WHERE call_id=?",
                (duration_ms, call_id),
            )
            await db.commit()

    async def get_call(self, call_id: str) -> Optional[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT call_id, start_time, duration_ms FROM calls WHERE call_id=?",
                (call_id,),
            )
            call_row = await cursor.fetchone()
            if not call_row:
                return None

            cursor = await db.execute(
                "SELECT speaker, text, start_ms, end_ms, interrupted "
                "FROM utterances WHERE call_id=? ORDER BY start_ms",
                (call_id,),
            )
            utts = await cursor.fetchall()

        return {
            "call_id": call_row[0],
            "start_time": call_row[1],
            "duration_ms": call_row[2],
            "utterances": [
                {
                    "speaker": r[0],
                    "text": r[1],
                    "start_ms": r[2],
                    "end_ms": r[3],
                    "interrupted": bool(r[4]),
                }
                for r in utts
            ],
        }

    async def list_calls(self) -> list[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT call_id, start_time, duration_ms FROM calls ORDER BY created_at DESC"
            )
            rows = await cursor.fetchall()
        return [{"call_id": r[0], "start_time": r[1], "duration_ms": r[2]} for r in rows]

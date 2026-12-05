import asyncio
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from google import genai
from openai import AsyncOpenAI

try:
    import psycopg2
    import psycopg2.extras
except ImportError:
    psycopg2 = None  # Falls back to SQLite when psycopg2 is not installed

DB_PATH = os.getenv("MEMORY_DB_PATH", "council_memory.db")
RECENT_TURNS_LIMIT = 4


def _database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


def _is_postgres() -> bool:
    return bool(_database_url()) and psycopg2 is not None


def _ph(count: int = 1) -> str:
    token = "%s" if _is_postgres() else "?"
    return ", ".join(token for _ in range(count))


@contextmanager
def _get_conn() -> Iterator[Any]:
    if _is_postgres():
        conn = psycopg2.connect(
            _database_url(),
            cursor_factory=psycopg2.extras.RealDictCursor,
        )
        try:
            yield conn
        finally:
            conn.close()
    else:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()


def _exec(conn: Any, query: str, params: tuple[Any, ...] = ()) -> Any:
    if _is_postgres():
        cur = conn.cursor()
        cur.execute(query, params)
        return cur
    return conn.execute(query, params)


def init_memory_db() -> None:
    id_col = "SERIAL PRIMARY KEY" if _is_postgres() else "INTEGER PRIMARY KEY AUTOINCREMENT"
    with _get_conn() as conn:
        _exec(
            conn,
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                pinned_facts TEXT DEFAULT '',
                rolling_summary TEXT DEFAULT '',
                updated_at TEXT
            )
            """,
        )
        _exec(
            conn,
            f"""
            CREATE TABLE IF NOT EXISTS messages (
                id {id_col},
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
        )
        _exec(
            conn,
            f"""
            CREATE TABLE IF NOT EXISTS chat_log (
                id {id_col},
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
        )
        conn.commit()


def ensure_session(session_id: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    p = "%s" if _is_postgres() else "?"
    with _get_conn() as conn:
        if _is_postgres():
            _exec(
                conn,
                f"INSERT INTO sessions (session_id, pinned_facts, rolling_summary, updated_at) "
                f"VALUES ({p}, '', '', {p}) ON CONFLICT (session_id) DO NOTHING",
                (session_id, now),
            )
        else:
            _exec(
                conn,
                f"INSERT OR IGNORE INTO sessions (session_id, pinned_facts, rolling_summary, updated_at) "
                f"VALUES ({p}, '', '', {p})",
                (session_id, now),
            )
        conn.commit()


def list_sessions() -> list[dict[str, Any]]:
    init_memory_db()
    with _get_conn() as conn:
        rows = _exec(
            conn,
            """
            SELECT s.session_id, s.pinned_facts, s.updated_at,
                   (SELECT COUNT(*) FROM chat_log c WHERE c.session_id = s.session_id) AS msg_count
            FROM sessions s
            ORDER BY s.updated_at DESC
            """,
        ).fetchall()
    return [
        {
            "session_id": r["session_id"],
            "pinned_facts": (r["pinned_facts"] or "")[:80],
            "updated_at": r["updated_at"],
            "msg_count": r["msg_count"],
        }
        for r in rows
    ]


def get_session_memory(session_id: str) -> dict[str, Any]:
    init_memory_db()
    ensure_session(session_id)
    p = "%s" if _is_postgres() else "?"
    with _get_conn() as conn:
        sess = _exec(
            conn,
            f"SELECT pinned_facts, rolling_summary, updated_at FROM sessions WHERE session_id = {p}",
            (session_id,),
        ).fetchone()
        rows = _exec(
            conn,
            f"SELECT id, role, content, created_at FROM messages WHERE session_id = {p} ORDER BY id DESC LIMIT {p}",
            (session_id, RECENT_TURNS_LIMIT * 2),
        ).fetchall()
        log_rows = _exec(
            conn,
            f"SELECT role, content, created_at FROM chat_log WHERE session_id = {p} ORDER BY id ASC LIMIT 60",
            (session_id,),
        ).fetchall()
        total_row = _exec(
            conn,
            f"SELECT COUNT(*) AS cnt FROM chat_log WHERE session_id = {p}",
            (session_id,),
        ).fetchone()
        total_count = total_row["cnt"] if total_row else 0

    recent = [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
    display_messages = [
        {"role": r["role"], "content": r["content"], "created_at": r["created_at"]}
        for r in log_rows
    ]
    return {
        "session_id": session_id,
        "storage_backend": "supabase-postgres" if _is_postgres() else "sqlite",
        "pinned_facts": sess["pinned_facts"] if sess else "",
        "rolling_summary": sess["rolling_summary"] if sess else "",
        "recent_messages": recent,
        "display_messages": display_messages,
        "total_messages": total_count,
    }


def format_memory_for_prompt(memory: dict[str, Any]) -> str:
    parts: list[str] = []
    if memory.get("pinned_facts", "").strip():
        parts.append(f"=== PINNED VERIFIED FACTS (DO NOT CONTRADICT) ===\n{memory['pinned_facts'].strip()}")
    if memory.get("rolling_summary", "").strip():
        parts.append(f"=== COMPRESSED EARLIER DISCUSSION SUMMARY ===\n{memory['rolling_summary'].strip()}")
    if memory.get("recent_messages"):
        recent_lines = [
            f"[{m['role'].upper()}]: {m['content'][:1200]}"
            for m in memory["recent_messages"]
        ]
        parts.append("=== RECENT CONVERSATION TURNS ===\n" + "\n".join(recent_lines))
    return "\n\n".join(parts)


def save_turn(session_id: str, user_prompt: str, council_reply: str) -> None:
    init_memory_db()
    ensure_session(session_id)
    now = datetime.now(timezone.utc).isoformat()
    p = "%s" if _is_postgres() else "?"
    with _get_conn() as conn:
        _exec(
            conn,
            f"INSERT INTO messages (session_id, role, content, created_at) VALUES ({p}, 'user', {p}, {p})",
            (session_id, user_prompt, now),
        )
        _exec(
            conn,
            f"INSERT INTO chat_log (session_id, role, content, created_at) VALUES ({p}, 'user', {p}, {p})",
            (session_id, user_prompt, now),
        )
        if council_reply.strip():
            _exec(
                conn,
                f"INSERT INTO messages (session_id, role, content, created_at) VALUES ({p}, 'council', {p}, {p})",
                (session_id, council_reply[:4000], now),
            )
            _exec(
                conn,
                f"INSERT INTO chat_log (session_id, role, content, created_at) VALUES ({p}, 'council', {p}, {p})",
                (session_id, council_reply[:6000], now),
            )
        _exec(
            conn,
            f"UPDATE sessions SET updated_at = {p} WHERE session_id = {p}",
            (now, session_id),
        )
        conn.commit()


def update_pinned_facts(session_id: str, pinned_facts: str) -> dict[str, Any]:
    init_memory_db()
    ensure_session(session_id)
    now = datetime.now(timezone.utc).isoformat()
    p = "%s" if _is_postgres() else "?"
    with _get_conn() as conn:
        _exec(
            conn,
            f"UPDATE sessions SET pinned_facts = {p}, updated_at = {p} WHERE session_id = {p}",
            (pinned_facts.strip(), now, session_id),
        )
        conn.commit()
    return get_session_memory(session_id)


def clear_session_memory(session_id: str) -> None:
    init_memory_db()
    p = "%s" if _is_postgres() else "?"
    with _get_conn() as conn:
        _exec(conn, f"DELETE FROM messages WHERE session_id = {p}", (session_id,))
        _exec(conn, f"DELETE FROM chat_log WHERE session_id = {p}", (session_id,))
        _exec(conn, f"DELETE FROM sessions WHERE session_id = {p}", (session_id,))
        conn.commit()


async def compress_old_turns_if_needed(
    session_id: str,
    gemini_key: str = "",
    openai_key: str = "",
) -> None:
    """
    Compresses older turns in `messages` (used for AI context) while keeping
    `chat_log` intact so the user always sees their full conversation in the UI.
    """
    init_memory_db()
    p = "%s" if _is_postgres() else "?"
    with _get_conn() as conn:
        rows = _exec(
            conn,
            f"SELECT id, role, content FROM messages WHERE session_id = {p} ORDER BY id ASC",
            (session_id,),
        ).fetchall()
        sess = _exec(
            conn,
            f"SELECT rolling_summary FROM sessions WHERE session_id = {p}",
            (session_id,),
        ).fetchone()

    keep_count = RECENT_TURNS_LIMIT * 2
    if len(rows) <= keep_count + 2:
        return

    older_rows = rows[:-keep_count]
    older_ids = tuple(r["id"] for r in older_rows)
    existing_summary = sess["rolling_summary"] if sess else ""

    transcript_chunk = "\n".join(f"{r['role'].upper()}: {r['content'][:800]}" for r in older_rows)
    compress_prompt = (
        "You are a Memory Compressor. Merge the existing summary and the new conversation turns into a crisp, "
        "factual bullet-point memory (max 250 words). Preserve all exact numbers, decisions, file names, and constraints. "
        "Do NOT invent anything.\n\n"
        f"Existing Summary:\n{existing_summary or 'None'}\n\n"
        f"Turns to Compress:\n{transcript_chunk}"
    )

    new_summary = ""
    if gemini_key:
        try:
            client = genai.Client(api_key=gemini_key)
            resp = await asyncio.to_thread(
                client.models.generate_content,
                model="gemini-2.5-flash",
                contents=compress_prompt,
            )
            new_summary = (resp.text or "").strip()
        except Exception:
            new_summary = ""
    elif openai_key:
        try:
            o_client = AsyncOpenAI(api_key=openai_key)
            resp = await o_client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": compress_prompt}],
                temperature=0.1,
            )
            new_summary = (resp.choices[0].message.content or "").strip()
        except Exception:
            new_summary = ""

    if new_summary:
        placeholders = _ph(len(older_ids))
        now = datetime.now(timezone.utc).isoformat()
        with _get_conn() as conn:
            _exec(
                conn,
                f"UPDATE sessions SET rolling_summary = {p}, updated_at = {p} WHERE session_id = {p}",
                (new_summary, now, session_id),
            )
            _exec(conn, f"DELETE FROM messages WHERE id IN ({placeholders})", older_ids)
            conn.commit()

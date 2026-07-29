"""
Camada de persistencia para rascunhos de conteudo AlgoEdge (Instagram/Telegram).
Standalone -- base de dados propria (instagram_drafts.db), nunca partilha
ficheiro com nenhuma base de dados de producao do sistema chamador.
"""
import sqlite3
import json
import os
from datetime import datetime, timezone
from contextlib import contextmanager

DB_PATH = os.path.join(os.path.dirname(__file__), "instagram_drafts.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS instagram_drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    summary_text TEXT NOT NULL,
    post_type TEXT,
    caption TEXT,
    caption_tiktok TEXT,
    hashtags TEXT,
    reasoning TEXT,
    slides_json TEXT,
    slides_autofix INTEGER DEFAULT 0,
    post_format TEXT DEFAULT 'carousel',
    preview_video_path TEXT,
    status TEXT NOT NULL DEFAULT 'gerado',
    destino TEXT,
    telegram_chat_id TEXT,
    telegram_message_id INTEGER,
    created_at TEXT NOT NULL,
    decided_at TEXT,
    published_telegram_at TEXT,
    published_instagram_at TEXT,
    tiktok_sent_at TEXT,
    publish_error TEXT
);
"""

@contextmanager
def _conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with _conn() as conn:
        conn.execute(SCHEMA)


def create_draft(summary_text: str, generated: dict) -> int:
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        cur = conn.execute(
            """INSERT INTO instagram_drafts
               (summary_text, post_type, caption, caption_tiktok, hashtags, reasoning, slides_json, slides_autofix, post_format, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'gerado', ?)""",
            (
                summary_text,
                generated.get("post_type"),
                generated.get("caption"),
                generated.get("caption_tiktok"),
                json.dumps(generated.get("hashtags", []), ensure_ascii=False),
                generated.get("reasoning"),
                json.dumps(generated["slides"], ensure_ascii=False) if generated.get("slides") else None,
                1 if generated.get("slides_autofix") else 0,
                generated.get("post_format") or "carousel",
                now,
            ),
        )
        return cur.lastrowid


def set_preview_video(draft_id: int, path):
    """Regista (ou limpa, com None) o MP4 de preview do Reel — o mesmo
    ficheiro que sera publicado, para garantir preview==publicado."""
    with _conn() as conn:
        conn.execute(
            "UPDATE instagram_drafts SET preview_video_path=? WHERE id=?",
            (path, draft_id),
        )


def set_telegram_message(draft_id: int, chat_id: str, message_id: int):
    with _conn() as conn:
        conn.execute(
            "UPDATE instagram_drafts SET telegram_chat_id=?, telegram_message_id=? WHERE id=?",
            (str(chat_id), message_id, draft_id),
        )


def get_draft(draft_id: int) -> dict:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM instagram_drafts WHERE id=?", (draft_id,)).fetchone()
        return dict(row) if row else None


def record_decision(draft_id: int, destino: str):
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "UPDATE instagram_drafts SET status='decidido', destino=?, decided_at=? WHERE id=?",
            (destino, now, draft_id),
        )


def mark_discarded(draft_id: int):
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            "UPDATE instagram_drafts SET status='descartado', decided_at=? WHERE id=?",
            (now, draft_id),
        )


def mark_published_telegram(draft_id: int, success: bool, error: str = None):
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        if success:
            conn.execute(
                "UPDATE instagram_drafts SET published_telegram_at=? WHERE id=?",
                (now, draft_id),
            )
        else:
            conn.execute(
                "UPDATE instagram_drafts SET publish_error=? WHERE id=?",
                (f"telegram: {error}", draft_id),
            )


def mark_tiktok_sent(draft_id: int) -> bool:
    """Reclama o envio do pacote TikTok (claim-before-send). Devolve False
    se ja tinha sido enviado — guarda de idempotencia contra duplicados."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        cur = conn.execute(
            "UPDATE instagram_drafts SET tiktok_sent_at=? WHERE id=? AND tiktok_sent_at IS NULL",
            (now, draft_id),
        )
        return cur.rowcount > 0


def clear_tiktok_sent(draft_id: int):
    """Liberta o claim quando o envio do pacote TikTok falhou, para que uma
    proxima passagem (ex.: retry IG) possa reenviar."""
    with _conn() as conn:
        conn.execute(
            "UPDATE instagram_drafts SET tiktok_sent_at=NULL WHERE id=?",
            (draft_id,),
        )


def mark_published_instagram(draft_id: int, success: bool, error: str = None):
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        if success:
            # limpa um erro instagram anterior (retry manual bem sucedido),
            # sem apagar um eventual erro telegram registado no mesmo campo
            conn.execute(
                """UPDATE instagram_drafts SET published_instagram_at=?,
                   publish_error = CASE WHEN publish_error LIKE 'instagram:%'
                                        THEN NULL ELSE publish_error END
                   WHERE id=?""",
                (now, draft_id),
            )
        else:
            conn.execute(
                "UPDATE instagram_drafts SET publish_error=? WHERE id=?",
                (f"instagram: {error}", draft_id),
            )

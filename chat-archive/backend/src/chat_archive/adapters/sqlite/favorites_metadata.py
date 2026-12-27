"""SQLite persistence helpers for synced WeChat favorites (record model v19, PSU-2.317 Phase 2).

Strictly server-side parsed domain storage: zero imports from `chat_archive.local` or any
decryption/Windows adapter. Enforces single-way append semantics: remote favorites are never
deleted because of local deletions or cache cleanup (`source_deleted_at` is stored only as a
soft marker).
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass

from chat_archive.domain.identity import (
    is_canonical_remote_favorite_id,
    remote_favorite_attachment_id,
)
from chat_archive.domain.tags import decode_tags_json, encode_tags_json, sort_tag_counts
from chat_archive.favorites_html_sanitize import rewrite_favorite_note_html_refs
from chat_archive.ports.metadata import (
    FavoriteArticleSyncInput,
    FavoriteAttachmentSyncInput,
    FavoriteSyncInput,
    StoredFavoriteArticle,
    StoredFavoriteAttachment,
    StoredFavoriteDetail,
    StoredFavoritePage,
    StoredFavoriteSummary,
)

_ALLOWED_CATEGORIES = frozenset(
    {"note", "article", "file", "record", "media", "voice", "text", "other"}
)


@dataclass(frozen=True)
class _AttRecord:
    attachment_id: str
    ordinal: int
    kind: str
    data_id: str | None
    file_name: str | None
    mime_type: str | None
    size: int | None
    duration_ms: int | None
    blob_id: str | None
    thumb_blob_id: str | None
    cache_status: str


@dataclass(frozen=True)
class _ArticleRecord:
    source_url: str
    status: str
    article_title: str | None
    author: str | None
    content_html_sanitized: str | None
    content_text: str | None
    failure_reason: str | None
    fetched_at: int


def install_favorites_tables(connection: sqlite3.Connection) -> None:
    """Create remote SQLite favorites tables and indexes atomically inside caller transaction."""
    for statement in (
        """
        CREATE TABLE IF NOT EXISTS archive_favorites (
            archive_id TEXT NOT NULL,
            source_account_id TEXT NOT NULL,
            favorite_id TEXT NOT NULL,
            fav_type INTEGER NOT NULL,
            category TEXT NOT NULL,
            type_label TEXT NOT NULL,
            title TEXT NOT NULL,
            summary TEXT NOT NULL,
            content_text TEXT NOT NULL,
            note_html_sanitized TEXT,
            payload_json TEXT,
            source_conversation_uid TEXT,
            source_sender_uid TEXT,
            source_display_name TEXT,
            source_message_key TEXT,
            source_url TEXT,
            favorited_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            source_deleted_at INTEGER,
            content_hash TEXT NOT NULL,
            tags_json TEXT,
            synced_at INTEGER NOT NULL,
            PRIMARY KEY (archive_id, source_account_id, favorite_id)
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS ix_archive_favorites_order
            ON archive_favorites (archive_id, source_account_id, favorited_at DESC, favorite_id DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS ix_archive_favorites_category
            ON archive_favorites (archive_id, category, favorited_at DESC, favorite_id DESC)
        """,
        """
        CREATE TABLE IF NOT EXISTS archive_favorite_attachments (
            archive_id TEXT NOT NULL,
            source_account_id TEXT NOT NULL,
            favorite_id TEXT NOT NULL,
            attachment_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            kind TEXT NOT NULL,
            data_id TEXT,
            file_name TEXT,
            mime_type TEXT,
            size INTEGER,
            duration_ms INTEGER,
            blob_id TEXT,
            thumb_blob_id TEXT,
            cache_status TEXT NOT NULL,
            PRIMARY KEY (archive_id, source_account_id, favorite_id, attachment_id),
            FOREIGN KEY (archive_id, source_account_id, favorite_id)
                REFERENCES archive_favorites(archive_id, source_account_id, favorite_id)
                ON DELETE CASCADE
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS archive_favorite_articles (
            archive_id TEXT NOT NULL,
            source_account_id TEXT NOT NULL,
            favorite_id TEXT NOT NULL,
            source_url TEXT NOT NULL,
            status TEXT NOT NULL,
            article_title TEXT,
            author TEXT,
            content_html_sanitized TEXT,
            content_text TEXT,
            failure_reason TEXT,
            fetched_at INTEGER NOT NULL,
            PRIMARY KEY (archive_id, source_account_id, favorite_id),
            FOREIGN KEY (archive_id, source_account_id, favorite_id)
                REFERENCES archive_favorites(archive_id, source_account_id, favorite_id)
                ON DELETE CASCADE
        )
        """,
    ):
        connection.execute(statement)


def favorites_schema_intact(connection: sqlite3.Connection) -> bool:
    tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'archive_favorite%'"
        ).fetchall()
    }
    if not {
        "archive_favorites",
        "archive_favorite_attachments",
        "archive_favorite_articles",
    }.issubset(tables):
        return False
    fav_cols = {
        str(row[1])
        for row in connection.execute("PRAGMA table_info(archive_favorites)").fetchall()
    }
    return "tags_json" in fav_cols


def _opt_row_str(row: sqlite3.Row, key: str) -> str | None:
    val = row[key]
    return str(val) if val is not None else None


def _opt_row_int(row: sqlite3.Row, key: str) -> int | None:
    val = row[key]
    return int(val) if val is not None else None


def _load_stored_attachments(
    connection: sqlite3.Connection,
    archive_id: str,
    source_account_id: str,
    favorite_id: str,
) -> list[_AttRecord]:
    rows = connection.execute(
        """
        SELECT attachment_id, ordinal, kind, data_id, file_name, mime_type, size,
               duration_ms, blob_id, thumb_blob_id, cache_status
        FROM archive_favorite_attachments
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        ORDER BY ordinal ASC, attachment_id ASC
        """,
        (archive_id, source_account_id, favorite_id),
    ).fetchall()
    return [
        _AttRecord(
            attachment_id=str(r["attachment_id"]),
            ordinal=int(r["ordinal"]),
            kind=str(r["kind"]),
            data_id=_opt_row_str(r, "data_id"),
            file_name=_opt_row_str(r, "file_name"),
            mime_type=_opt_row_str(r, "mime_type"),
            size=_opt_row_int(r, "size"),
            duration_ms=_opt_row_int(r, "duration_ms"),
            blob_id=_opt_row_str(r, "blob_id"),
            thumb_blob_id=_opt_row_str(r, "thumb_blob_id"),
            cache_status=str(r["cache_status"]),
        )
        for r in rows
    ]


def _load_stored_article(
    connection: sqlite3.Connection,
    archive_id: str,
    source_account_id: str,
    favorite_id: str,
) -> _ArticleRecord | None:
    row = connection.execute(
        """
        SELECT source_url, status, article_title, author, content_html_sanitized,
               content_text, failure_reason, fetched_at
        FROM archive_favorite_articles
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        """,
        (archive_id, source_account_id, favorite_id),
    ).fetchone()
    if row is None:
        return None
    return _ArticleRecord(
        source_url=str(row["source_url"]),
        status=str(row["status"]),
        article_title=_opt_row_str(row, "article_title"),
        author=_opt_row_str(row, "author"),
        content_html_sanitized=_opt_row_str(row, "content_html_sanitized"),
        content_text=_opt_row_str(row, "content_text"),
        failure_reason=_opt_row_str(row, "failure_reason"),
        fetched_at=int(row["fetched_at"]),
    )


def _att_from_input(att: FavoriteAttachmentSyncInput) -> _AttRecord:
    return _AttRecord(
        attachment_id=att.attachment_id,
        ordinal=int(att.ordinal),
        kind=att.kind,
        data_id=att.data_id,
        file_name=att.file_name,
        mime_type=att.mime_type,
        size=att.size,
        duration_ms=att.duration_ms,
        blob_id=att.blob_id,
        thumb_blob_id=att.thumb_blob_id,
        cache_status="ready" if att.blob_id else "uncached",
    )


def _article_from_input(art: FavoriteArticleSyncInput) -> _ArticleRecord:
    return _ArticleRecord(
        source_url=art.source_url,
        status=art.status,
        article_title=art.article_title,
        author=art.author,
        content_html_sanitized=art.content_html_sanitized,
        content_text=art.content_text,
        failure_reason=art.failure_reason,
        fetched_at=int(art.fetched_at),
    )


def _delete_favorite_row(
    connection: sqlite3.Connection,
    archive_id: str,
    source_account_id: str,
    favorite_id: str,
) -> None:
    """Delete one favorite row child-before-parent (safe with foreign_keys ON or OFF)."""
    connection.execute(
        """
        DELETE FROM archive_favorite_attachments
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        """,
        (archive_id, source_account_id, favorite_id),
    )
    connection.execute(
        """
        DELETE FROM archive_favorite_articles
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        """,
        (archive_id, source_account_id, favorite_id),
    )
    connection.execute(
        """
        DELETE FROM archive_favorites
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        """,
        (archive_id, source_account_id, favorite_id),
    )


def _merge_attachments_into_target(
    connection: sqlite3.Connection,
    archive_id: str,
    target_account: str,
    target_fav_id: str,
    incoming_atts: Sequence[_AttRecord],
    *,
    same_favorite_id: bool,
) -> dict[str, str]:
    """Monotonically align & merge attachments into ``target_fav_id`` without duplicating ordinals.

    Returns a mapping ``incoming_attachment_id -> target_attachment_id`` so callers can
    rewrite inline ``note_html_sanitized`` image references when folding cross-device rows.
    """
    existing = _load_stored_attachments(connection, archive_id, target_account, target_fav_id)
    existing_by_id = {att.attachment_id: att for att in existing}
    used_existing_ids: set[str] = set()
    occupied_ids: set[str] = set(existing_by_id)
    att_id_map: dict[str, str] = {}

    def _find_match(inc: _AttRecord) -> _AttRecord | None:
        direct = existing_by_id.get(inc.attachment_id)
        if direct is not None:
            return direct
        if inc.data_id:
            for ex in existing:
                if (
                    ex.attachment_id not in used_existing_ids
                    and ex.data_id == inc.data_id
                    and ex.kind == inc.kind
                ):
                    return ex
        for ex in existing:
            if (
                ex.attachment_id not in used_existing_ids
                and ex.ordinal == inc.ordinal
                and ex.kind == inc.kind
            ):
                return ex
        for ex in existing:
            if ex.attachment_id not in used_existing_ids and ex.ordinal == inc.ordinal:
                return ex
        return None

    for inc in incoming_atts:
        matched = _find_match(inc)
        if matched is not None:
            used_existing_ids.add(matched.attachment_id)
            att_id_map[inc.attachment_id] = matched.attachment_id
            if same_favorite_id:
                merged_blob = inc.blob_id if inc.blob_id is not None else matched.blob_id
                merged_thumb = (
                    inc.thumb_blob_id if inc.thumb_blob_id is not None else matched.thumb_blob_id
                )
                merged_data_id = inc.data_id if inc.data_id is not None else matched.data_id
                merged_file_name = (
                    inc.file_name if inc.file_name is not None else matched.file_name
                )
                merged_mime = inc.mime_type if inc.mime_type is not None else matched.mime_type
                merged_size = inc.size if inc.size is not None else matched.size
                merged_dur = (
                    inc.duration_ms if inc.duration_ms is not None else matched.duration_ms
                )
                merged_ordinal = inc.ordinal
                merged_kind = inc.kind
            else:
                merged_blob = matched.blob_id if matched.blob_id is not None else inc.blob_id
                merged_thumb = (
                    matched.thumb_blob_id
                    if matched.thumb_blob_id is not None
                    else inc.thumb_blob_id
                )
                merged_data_id = matched.data_id if matched.data_id is not None else inc.data_id
                merged_file_name = (
                    matched.file_name if matched.file_name is not None else inc.file_name
                )
                merged_mime = matched.mime_type if matched.mime_type is not None else inc.mime_type
                merged_size = matched.size if matched.size is not None else inc.size
                merged_dur = (
                    matched.duration_ms if matched.duration_ms is not None else inc.duration_ms
                )
                merged_ordinal = matched.ordinal
                merged_kind = matched.kind
            merged_status = (
                "ready"
                if merged_blob is not None
                or matched.cache_status == "ready"
                or inc.cache_status == "ready"
                else "uncached"
            )
            merged_att = _AttRecord(
                attachment_id=matched.attachment_id,
                ordinal=merged_ordinal,
                kind=merged_kind,
                data_id=merged_data_id,
                file_name=merged_file_name,
                mime_type=merged_mime,
                size=merged_size,
                duration_ms=merged_dur,
                blob_id=merged_blob,
                thumb_blob_id=merged_thumb,
                cache_status=merged_status,
            )
            existing_by_id[matched.attachment_id] = merged_att
            for idx, item in enumerate(existing):
                if item.attachment_id == matched.attachment_id:
                    existing[idx] = merged_att
                    break
            connection.execute(
                """
                UPDATE archive_favorite_attachments SET
                    ordinal = ?,
                    kind = ?,
                    data_id = ?,
                    file_name = ?,
                    mime_type = ?,
                    size = ?,
                    duration_ms = ?,
                    blob_id = ?,
                    thumb_blob_id = ?,
                    cache_status = ?
                WHERE archive_id = ? AND source_account_id = ?
                  AND favorite_id = ? AND attachment_id = ?
                """,
                (
                    merged_ordinal,
                    merged_kind,
                    merged_data_id,
                    merged_file_name,
                    merged_mime,
                    merged_size,
                    merged_dur,
                    merged_blob,
                    merged_thumb,
                    merged_status,
                    archive_id,
                    target_account,
                    target_fav_id,
                    matched.attachment_id,
                ),
            )
            continue

        if same_favorite_id:
            new_att_id = inc.attachment_id
        else:
            derived = remote_favorite_attachment_id(
                favorite_id=target_fav_id, ordinal=inc.ordinal
            )
            if derived not in occupied_ids:
                new_att_id = derived
            elif inc.attachment_id not in occupied_ids:
                new_att_id = inc.attachment_id
            else:
                suffix = 1
                while f"{derived}_{suffix}" in occupied_ids:
                    suffix += 1
                new_att_id = f"{derived}_{suffix}"
        occupied_ids.add(new_att_id)
        used_existing_ids.add(new_att_id)
        att_id_map[inc.attachment_id] = new_att_id
        new_status = "ready" if inc.blob_id else inc.cache_status
        inserted_att = _AttRecord(
            attachment_id=new_att_id,
            ordinal=inc.ordinal,
            kind=inc.kind,
            data_id=inc.data_id,
            file_name=inc.file_name,
            mime_type=inc.mime_type,
            size=inc.size,
            duration_ms=inc.duration_ms,
            blob_id=inc.blob_id,
            thumb_blob_id=inc.thumb_blob_id,
            cache_status=new_status,
        )
        existing.append(inserted_att)
        existing_by_id[new_att_id] = inserted_att
        connection.execute(
            """
            INSERT INTO archive_favorite_attachments (
                archive_id, source_account_id, favorite_id, attachment_id,
                ordinal, kind, data_id, file_name, mime_type, size,
                duration_ms, blob_id, thumb_blob_id, cache_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(archive_id, source_account_id, favorite_id, attachment_id) DO UPDATE SET
                ordinal = excluded.ordinal,
                kind = excluded.kind,
                data_id = COALESCE(excluded.data_id, archive_favorite_attachments.data_id),
                file_name = COALESCE(excluded.file_name, archive_favorite_attachments.file_name),
                mime_type = COALESCE(excluded.mime_type, archive_favorite_attachments.mime_type),
                size = COALESCE(excluded.size, archive_favorite_attachments.size),
                duration_ms = COALESCE(excluded.duration_ms, archive_favorite_attachments.duration_ms),
                blob_id = COALESCE(excluded.blob_id, archive_favorite_attachments.blob_id),
                thumb_blob_id = COALESCE(excluded.thumb_blob_id, archive_favorite_attachments.thumb_blob_id),
                cache_status = CASE
                    WHEN archive_favorite_attachments.blob_id IS NOT NULL
                         OR excluded.blob_id IS NOT NULL
                         OR archive_favorite_attachments.cache_status = 'ready'
                         OR excluded.cache_status = 'ready' THEN 'ready'
                    ELSE excluded.cache_status
                END
            """,
            (
                archive_id,
                target_account,
                target_fav_id,
                new_att_id,
                inc.ordinal,
                inc.kind,
                inc.data_id,
                inc.file_name,
                inc.mime_type,
                inc.size,
                inc.duration_ms,
                inc.blob_id,
                inc.thumb_blob_id,
                new_status,
            ),
        )
    return att_id_map


def _merge_article_into_target(
    connection: sqlite3.Connection,
    archive_id: str,
    target_account: str,
    target_fav_id: str,
    incoming: _ArticleRecord | None,
    *,
    overwrite_ready_on_same_or_newer: bool = False,
) -> None:
    """Monotonically merge an article snapshot (never downgrade an existing 'ready' snapshot)."""
    if incoming is None:
        return
    prev = _load_stored_article(connection, archive_id, target_account, target_fav_id)
    inc_ready = incoming.status == "ready"
    prev_ready = prev is not None and prev.status == "ready"
    if prev is None:
        should_write = True
    elif inc_ready and not prev_ready:
        should_write = True
    elif inc_ready and prev_ready:
        should_write = (
            incoming.fetched_at >= prev.fetched_at
            if overwrite_ready_on_same_or_newer
            else incoming.fetched_at > prev.fetched_at
        )
    elif not prev_ready and not inc_ready:
        should_write = (
            incoming.fetched_at >= prev.fetched_at
            if overwrite_ready_on_same_or_newer
            else incoming.fetched_at > prev.fetched_at
        )
    else:
        should_write = False
    if not should_write:
        return
    connection.execute(
        """
        INSERT INTO archive_favorite_articles (
            archive_id, source_account_id, favorite_id, source_url, status,
            article_title, author, content_html_sanitized, content_text,
            failure_reason, fetched_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(archive_id, source_account_id, favorite_id) DO UPDATE SET
            source_url = excluded.source_url,
            status = excluded.status,
            article_title = excluded.article_title,
            author = excluded.author,
            content_html_sanitized = excluded.content_html_sanitized,
            content_text = excluded.content_text,
            failure_reason = excluded.failure_reason,
            fetched_at = excluded.fetched_at
        """,
        (
            archive_id,
            target_account,
            target_fav_id,
            incoming.source_url,
            incoming.status,
            incoming.article_title,
            incoming.author,
            incoming.content_html_sanitized,
            incoming.content_text,
            incoming.failure_reason,
            incoming.fetched_at,
        ),
    )


def _favorite_survivor_rank(
    connection: sqlite3.Connection,
    archive_id: str,
    source_account_id: str,
    row: sqlite3.Row,
) -> tuple[int, int, int, int, int, str]:
    """Deterministic ranking for choosing the surviving favorite_id among duplicate copies.

    Lower tuple wins:
    1. Canonical cross-device ``fav_r_*`` always beats legacy ``fav_*``.
    2. More ``ready`` attachments beats fewer.
    3. Having a ``ready`` article snapshot beats lacking one.
    4. Having a complete source jump beats lacking one.
    5. Newer ``updated_at`` beats older.
    6. Lexicographically smaller ``favorite_id`` breaks ties deterministically.
    """
    fav_id = str(row["favorite_id"])
    ready_atts = int(
        connection.execute(
            """
            SELECT COUNT(*) FROM archive_favorite_attachments
            WHERE archive_id = ? AND source_account_id = ?
              AND favorite_id = ? AND cache_status = 'ready'
            """,
            (archive_id, source_account_id, fav_id),
        ).fetchone()[0]
    )
    has_ready_art = int(
        connection.execute(
            """
            SELECT EXISTS(
                SELECT 1 FROM archive_favorite_articles
                WHERE archive_id = ? AND source_account_id = ?
                  AND favorite_id = ? AND status = 'ready'
            )
            """,
            (archive_id, source_account_id, fav_id),
        ).fetchone()[0]
    )
    has_jump = int(
        row["source_conversation_uid"] is not None and row["source_message_key"] is not None
    )
    return (
        0 if is_canonical_remote_favorite_id(fav_id) else 1,
        -ready_atts,
        -has_ready_art,
        -has_jump,
        -int(row["updated_at"]),
        fav_id,
    )


def _merge_source_jump_pair(
    primary_conv: str | None,
    primary_msg: str | None,
    fallback_conv: str | None,
    fallback_msg: str | None,
) -> tuple[str | None, str | None]:
    """Preserve complete ``(source_conversation_uid, source_message_key)`` pairs together."""
    if primary_conv is not None and primary_msg is not None:
        return primary_conv, primary_msg
    if fallback_conv is not None and fallback_msg is not None:
        return fallback_conv, fallback_msg
    return (
        primary_conv if primary_conv is not None else fallback_conv,
        primary_msg if primary_msg is not None else fallback_msg,
    )


def _fold_stored_favorite_into_target(
    connection: sqlite3.Connection,
    archive_id: str,
    *,
    src_account: str,
    src_fav_id: str,
    dst_account: str,
    dst_fav_id: str,
) -> bool:
    """Fold one stored favorite (with attachments & article) into an existing target and remove it."""
    if src_account == dst_account and src_fav_id == dst_fav_id:
        return False
    src_row = connection.execute(
        """
        SELECT * FROM archive_favorites
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        """,
        (archive_id, src_account, src_fav_id),
    ).fetchone()
    dst_row = connection.execute(
        """
        SELECT * FROM archive_favorites
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        """,
        (archive_id, dst_account, dst_fav_id),
    ).fetchone()
    if src_row is None or dst_row is None:
        return False

    src_atts = _load_stored_attachments(connection, archive_id, src_account, src_fav_id)
    att_id_map = _merge_attachments_into_target(
        connection,
        archive_id,
        dst_account,
        dst_fav_id,
        src_atts,
        same_favorite_id=(src_fav_id == dst_fav_id),
    )
    src_article = _load_stored_article(connection, archive_id, src_account, src_fav_id)
    _merge_article_into_target(
        connection,
        archive_id,
        dst_account,
        dst_fav_id,
        src_article,
        overwrite_ready_on_same_or_newer=False,
    )

    src_updated = int(src_row["updated_at"])
    dst_updated = int(dst_row["updated_at"])
    src_wins = src_updated > dst_updated
    winner = src_row if src_wins else dst_row
    fallback = dst_row if src_wins else src_row

    src_note_raw = _opt_row_str(src_row, "note_html_sanitized")
    src_note = (
        rewrite_favorite_note_html_refs(
            src_note_raw, target_favorite_id=dst_fav_id, attachment_id_map=att_id_map
        )
        if src_note_raw is not None and src_fav_id != dst_fav_id
        else src_note_raw
    )
    dst_note = _opt_row_str(dst_row, "note_html_sanitized")
    merged_note = (src_note if src_note is not None else dst_note) if src_wins else (
        dst_note if dst_note is not None else src_note
    )

    merged_summary = str(winner["summary"])
    merged_content_text = str(winner["content_text"])
    if not src_wins and dst_note is None and src_note is not None:
        src_text = str(src_row["content_text"])
        if len(src_text) > len(merged_content_text):
            merged_content_text = src_text
            if str(src_row["summary"]):
                merged_summary = str(src_row["summary"])

    if src_updated > dst_updated:
        merged_deleted = _opt_row_int(src_row, "source_deleted_at")
    elif dst_updated > src_updated:
        merged_deleted = _opt_row_int(dst_row, "source_deleted_at")
    else:
        src_del = _opt_row_int(src_row, "source_deleted_at")
        dst_del = _opt_row_int(dst_row, "source_deleted_at")
        merged_deleted = None if (src_del is None or dst_del is None) else dst_del

    merged_conv, merged_msg = _merge_source_jump_pair(
        _opt_row_str(winner, "source_conversation_uid"),
        _opt_row_str(winner, "source_message_key"),
        _opt_row_str(fallback, "source_conversation_uid"),
        _opt_row_str(fallback, "source_message_key"),
    )

    connection.execute(
        """
        UPDATE archive_favorites SET
            fav_type = ?,
            category = ?,
            type_label = ?,
            title = ?,
            summary = ?,
            content_text = ?,
            note_html_sanitized = ?,
            payload_json = ?,
            source_conversation_uid = ?,
            source_sender_uid = ?,
            source_display_name = ?,
            source_message_key = ?,
            source_url = ?,
            favorited_at = ?,
            updated_at = ?,
            source_deleted_at = ?,
            content_hash = ?,
            tags_json = ?,
            synced_at = ?
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        """,
        (
            int(winner["fav_type"]),
            str(winner["category"]),
            str(winner["type_label"]),
            str(winner["title"]),
            merged_summary,
            merged_content_text,
            merged_note,
            winner["payload_json"]
            if winner["payload_json"] is not None
            else fallback["payload_json"],
            merged_conv,
            winner["source_sender_uid"]
            if winner["source_sender_uid"] is not None
            else fallback["source_sender_uid"],
            winner["source_display_name"]
            if winner["source_display_name"] is not None
            else fallback["source_display_name"],
            merged_msg,
            winner["source_url"] if winner["source_url"] is not None else fallback["source_url"],
            int(winner["favorited_at"]),
            int(winner["updated_at"]),
            merged_deleted,
            str(winner["content_hash"]),
            winner["tags_json"] if winner["tags_json"] is not None else fallback["tags_json"],
            max(int(src_row["synced_at"]), int(dst_row["synced_at"])),
            archive_id,
            dst_account,
            dst_fav_id,
        ),
    )
    _delete_favorite_row(connection, archive_id, src_account, src_fav_id)
    return True


def _find_matching_favorites(
    connection: sqlite3.Connection,
    archive_id: str,
    source_account_id: str,
    *,
    favorite_id: str,
    fav_type: int,
    favorited_at: int,
    content_hash: str,
) -> list[sqlite3.Row]:
    """Return existing rows under ``(archive_id, source_account_id)`` matching ID or logical key."""
    if content_hash:
        return connection.execute(
            """
            SELECT * FROM archive_favorites
            WHERE archive_id = ? AND source_account_id = ?
              AND (
                  favorite_id = ?
                  OR (fav_type = ? AND favorited_at = ? AND content_hash = ?)
              )
            ORDER BY favorite_id ASC
            """,
            (archive_id, source_account_id, favorite_id, int(fav_type), int(favorited_at), content_hash),
        ).fetchall()
    return connection.execute(
        """
        SELECT * FROM archive_favorites
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        """,
        (archive_id, source_account_id, favorite_id),
    ).fetchall()


def _insert_new_favorite_item(
    connection: sqlite3.Connection,
    archive_id: str,
    source_account_id: str,
    item: FavoriteSyncInput,
    *,
    now: int,
) -> None:
    resolved_tags_json = encode_tags_json(item.tags) if item.tags is not None else None
    connection.execute(
        """
        INSERT INTO archive_favorites (
            archive_id, source_account_id, favorite_id, fav_type, category,
            type_label, title, summary, content_text, note_html_sanitized,
            payload_json, source_conversation_uid, source_sender_uid,
            source_display_name, source_message_key, source_url,
            favorited_at, updated_at, source_deleted_at, content_hash, tags_json, synced_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            archive_id,
            source_account_id,
            item.favorite_id,
            int(item.fav_type),
            item.category if item.category in _ALLOWED_CATEGORIES else "other",
            item.type_label,
            item.title,
            item.summary,
            item.content_text,
            item.note_html_sanitized,
            item.payload_json,
            item.source_conversation_uid,
            item.source_sender_uid,
            item.source_display_name,
            item.source_message_key,
            item.source_url,
            int(item.favorited_at),
            int(item.updated_at),
            item.source_deleted_at,
            item.content_hash,
            resolved_tags_json,
            now,
        ),
    )
    _merge_attachments_into_target(
        connection,
        archive_id,
        source_account_id,
        item.favorite_id,
        [_att_from_input(a) for a in item.attachments],
        same_favorite_id=True,
    )
    if item.article_snapshot is not None:
        _merge_article_into_target(
            connection,
            archive_id,
            source_account_id,
            item.favorite_id,
            _article_from_input(item.article_snapshot),
            overwrite_ready_on_same_or_newer=True,
        )


def _merge_incoming_item_into_existing(
    connection: sqlite3.Connection,
    archive_id: str,
    source_account_id: str,
    target_fav_id: str,
    item: FavoriteSyncInput,
    *,
    now: int,
) -> None:
    same_id = item.favorite_id == target_fav_id
    att_id_map = _merge_attachments_into_target(
        connection,
        archive_id,
        source_account_id,
        target_fav_id,
        [_att_from_input(a) for a in item.attachments],
        same_favorite_id=same_id,
    )
    if item.article_snapshot is not None:
        _merge_article_into_target(
            connection,
            archive_id,
            source_account_id,
            target_fav_id,
            _article_from_input(item.article_snapshot),
            overwrite_ready_on_same_or_newer=True,
        )

    existing = connection.execute(
        """
        SELECT * FROM archive_favorites
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        """,
        (archive_id, source_account_id, target_fav_id),
    ).fetchone()
    if existing is None:
        return

    inc_note = (
        rewrite_favorite_note_html_refs(
            item.note_html_sanitized,
            target_favorite_id=target_fav_id,
            attachment_id_map=att_id_map,
        )
        if item.note_html_sanitized is not None and not same_id
        else item.note_html_sanitized
    )
    ex_note = _opt_row_str(existing, "note_html_sanitized")
    inc_updated = int(item.updated_at)
    ex_updated = int(existing["updated_at"])

    if inc_updated >= ex_updated:
        resolved_tags_json = (
            _opt_row_str(existing, "tags_json")
            if item.tags is None
            else encode_tags_json(item.tags)
        )
        merged_note = inc_note if inc_note is not None else ex_note
        merged_conv, merged_msg = _merge_source_jump_pair(
            item.source_conversation_uid,
            item.source_message_key,
            _opt_row_str(existing, "source_conversation_uid"),
            _opt_row_str(existing, "source_message_key"),
        )
        if inc_updated == ex_updated and not same_id:
            ex_del = _opt_row_int(existing, "source_deleted_at")
            merged_deleted = None if (item.source_deleted_at is None or ex_del is None) else item.source_deleted_at
        else:
            merged_deleted = item.source_deleted_at
        connection.execute(
            """
            UPDATE archive_favorites SET
                fav_type = ?,
                category = ?,
                type_label = ?,
                title = ?,
                summary = ?,
                content_text = ?,
                note_html_sanitized = ?,
                payload_json = ?,
                source_conversation_uid = ?,
                source_sender_uid = ?,
                source_display_name = ?,
                source_message_key = ?,
                source_url = ?,
                favorited_at = ?,
                updated_at = ?,
                source_deleted_at = ?,
                content_hash = ?,
                tags_json = ?,
                synced_at = ?
            WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
            """,
            (
                int(item.fav_type),
                item.category if item.category in _ALLOWED_CATEGORIES else "other",
                item.type_label,
                item.title,
                item.summary,
                item.content_text,
                merged_note,
                item.payload_json if item.payload_json is not None else existing["payload_json"],
                merged_conv,
                item.source_sender_uid
                if item.source_sender_uid is not None
                else existing["source_sender_uid"],
                item.source_display_name
                if item.source_display_name is not None
                else existing["source_display_name"],
                merged_msg,
                item.source_url if item.source_url is not None else existing["source_url"],
                int(item.favorited_at),
                inc_updated,
                merged_deleted,
                item.content_hash,
                resolved_tags_json,
                now,
                archive_id,
                source_account_id,
                target_fav_id,
            ),
        )
    else:
        # Incoming item is older than stored row: never overwrite newer metadata,
        # but still backfill missing enrichment columns monotonically.
        merged_note = ex_note if ex_note is not None else inc_note
        merged_summary = str(existing["summary"])
        merged_content_text = str(existing["content_text"])
        if ex_note is None and inc_note is not None and len(item.content_text) > len(merged_content_text):
            merged_content_text = item.content_text
            if item.summary:
                merged_summary = item.summary
        merged_conv, merged_msg = _merge_source_jump_pair(
            _opt_row_str(existing, "source_conversation_uid"),
            _opt_row_str(existing, "source_message_key"),
            item.source_conversation_uid,
            item.source_message_key,
        )
        ex_tags = _opt_row_str(existing, "tags_json")
        merged_tags = ex_tags if ex_tags is not None else (
            encode_tags_json(item.tags) if item.tags is not None else None
        )
        connection.execute(
            """
            UPDATE archive_favorites SET
                summary = ?,
                content_text = ?,
                note_html_sanitized = ?,
                payload_json = ?,
                source_conversation_uid = ?,
                source_sender_uid = ?,
                source_display_name = ?,
                source_message_key = ?,
                source_url = ?,
                tags_json = ?
            WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
            """,
            (
                merged_summary,
                merged_content_text,
                merged_note,
                existing["payload_json"]
                if existing["payload_json"] is not None
                else item.payload_json,
                merged_conv,
                existing["source_sender_uid"]
                if existing["source_sender_uid"] is not None
                else item.source_sender_uid,
                existing["source_display_name"]
                if existing["source_display_name"] is not None
                else item.source_display_name,
                merged_msg,
                existing["source_url"] if existing["source_url"] is not None else item.source_url,
                merged_tags,
                archive_id,
                source_account_id,
                target_fav_id,
            ),
        )


def publish_favorites_tx(
    connection: sqlite3.Connection,
    archive_id: str,
    source_account_id: str,
    items: Sequence[FavoriteSyncInput],
) -> int:
    """Idempotently upsert favorites with cross-device logical deduplication (PSU-2.343).

    Matches incoming items by ``favorite_id`` OR logical key
    ``(fav_type, favorited_at, content_hash)`` within ``(archive_id, source_account_id)``:
    - Canonical ``fav_r_*`` IDs always supersede legacy ``fav_*`` aliases in place.
    - Legacy pushes from un-upgraded devices fold monotonically into existing canonical or
      winning rows without creating duplicates or downgrading ready attachments/articles.
    - Never deletes unrelated favorites (single-way append semantics preserved).
    """
    now = int(time.time())
    accepted = 0
    for item in items:
        matches = _find_matching_favorites(
            connection,
            archive_id,
            source_account_id,
            favorite_id=item.favorite_id,
            fav_type=int(item.fav_type),
            favorited_at=int(item.favorited_at),
            content_hash=item.content_hash,
        )
        if not matches:
            _insert_new_favorite_item(connection, archive_id, source_account_id, item, now=now)
            accepted += 1
            continue

        matched_ids = {str(r["favorite_id"]) for r in matches}
        if is_canonical_remote_favorite_id(item.favorite_id):
            target_fav_id = item.favorite_id
        else:
            canonical_matches = [
                r for r in matches if is_canonical_remote_favorite_id(str(r["favorite_id"]))
            ]
            if canonical_matches:
                winner_row = min(
                    canonical_matches,
                    key=lambda r: _favorite_survivor_rank(
                        connection, archive_id, source_account_id, r
                    ),
                )
                target_fav_id = str(winner_row["favorite_id"])
            elif len(matches) == 1 and item.favorite_id in matched_ids:
                target_fav_id = item.favorite_id
            else:
                winner_row = min(
                    matches,
                    key=lambda r: _favorite_survivor_rank(
                        connection, archive_id, source_account_id, r
                    ),
                )
                target_fav_id = str(winner_row["favorite_id"])

        if target_fav_id not in matched_ids:
            # Promoting legacy alias(es) into a brand-new canonical favorite_id.
            _insert_new_favorite_item(connection, archive_id, source_account_id, item, now=now)
            for legacy_row in matches:
                _fold_stored_favorite_into_target(
                    connection,
                    archive_id,
                    src_account=source_account_id,
                    src_fav_id=str(legacy_row["favorite_id"]),
                    dst_account=source_account_id,
                    dst_fav_id=target_fav_id,
                )
        else:
            # Fold any extra duplicate stored rows into target_fav_id first, then apply incoming.
            for other_row in matches:
                other_id = str(other_row["favorite_id"])
                if other_id != target_fav_id:
                    _fold_stored_favorite_into_target(
                        connection,
                        archive_id,
                        src_account=source_account_id,
                        src_fav_id=other_id,
                        dst_account=source_account_id,
                        dst_fav_id=target_fav_id,
                    )
            _merge_incoming_item_into_existing(
                connection, archive_id, source_account_id, target_fav_id, item, now=now
            )
        accepted += 1
    return accepted


def _parse_cursor(cursor: str | None) -> tuple[int, str, str] | None:
    if not cursor:
        return None
    parts = cursor.split("|", 2)
    if len(parts) != 3:
        raise ValueError("invalid favorite cursor")
    return int(parts[0]), parts[1], parts[2]


def _encode_cursor(favorited_at: int, favorite_id: str, source_account_id: str) -> str:
    return f"{favorited_at}|{favorite_id}|{source_account_id}"


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_favorites_query(
    connection: sqlite3.Connection,
    archive_id: str,
    *,
    source_account_id: str | None = None,
    category: str | None = None,
    q: str | None = None,
    tag: str | None = None,
    cursor: str | None = None,
    limit: int = 50,
) -> StoredFavoritePage:
    clamped = max(1, min(int(limit), 100))
    base_where = ["f.archive_id = ?"]
    base_params: list[object] = [archive_id]
    if source_account_id:
        base_where.append("f.source_account_id = ?")
        base_params.append(source_account_id)

    base_sql = " AND ".join(base_where)
    count_rows = connection.execute(
        f"SELECT f.category, COUNT(*) AS cnt FROM archive_favorites f WHERE {base_sql} GROUP BY f.category",  # noqa: S608
        base_params,
    ).fetchall()
    category_counts: dict[str, int] = {}
    total_count = 0
    for row in count_rows:
        cnt = int(row["cnt"])
        category_counts[str(row["category"])] = cnt
        total_count += cnt

    tag_count_rows = connection.execute(
        f"""
        SELECT je.value AS tag_name, COUNT(*) AS cnt
        FROM archive_favorites f,
             json_each(CASE WHEN json_valid(f.tags_json) THEN f.tags_json ELSE '[]' END) AS je
        WHERE {base_sql} AND f.tags_json IS NOT NULL
        GROUP BY je.value
        """,  # noqa: S608
        base_params,
    ).fetchall()
    tag_counts = sort_tag_counts(
        {
            str(row["tag_name"]): int(row["cnt"])
            for row in tag_count_rows
            if isinstance(row["tag_name"], str) and row["tag_name"].strip()
        }
    )

    where = list(base_where)
    params: list[object] = list(base_params)
    if category:
        where.append("f.category = ?")
        params.append(category)
    clean_tag = (tag or "").strip()
    if clean_tag:
        where.append(
            "f.tags_json IS NOT NULL AND EXISTS ("
            "SELECT 1 FROM json_each("
            "CASE WHEN json_valid(f.tags_json) THEN f.tags_json ELSE '[]' END) AS jt "
            "WHERE jt.value = ?"
            ")"
        )
        params.append(clean_tag)
    term = (q or "").strip()
    if term:
        like_pat = f"%{_escape_like(term)}%"
        where.append(
            "(f.title LIKE ? ESCAPE '\\' OR f.summary LIKE ? ESCAPE '\\' "
            "OR f.content_text LIKE ? ESCAPE '\\' OR COALESCE(f.source_display_name, '') LIKE ? ESCAPE '\\' "
            "OR COALESCE(f.source_url, '') LIKE ? ESCAPE '\\' "
            "OR (f.tags_json IS NOT NULL AND EXISTS ("
            "SELECT 1 FROM json_each("
            "CASE WHEN json_valid(f.tags_json) THEN f.tags_json ELSE '[]' END) AS jtq "
            "WHERE jtq.value LIKE ? ESCAPE '\\')) "
            "OR EXISTS (SELECT 1 FROM archive_favorite_articles a "
            "WHERE a.archive_id = f.archive_id AND a.source_account_id = f.source_account_id "
            "AND a.favorite_id = f.favorite_id AND a.status = 'ready' "
            "AND COALESCE(a.content_text, '') LIKE ? ESCAPE '\\'))"
        )
        params.extend([like_pat] * 7)

    parsed_cursor = _parse_cursor(cursor)
    if parsed_cursor is not None:
        c_time, c_id, c_acc = parsed_cursor
        where.append(
            "(f.favorited_at < ? OR (f.favorited_at = ? AND (f.favorite_id < ? "
            "OR (f.favorite_id = ? AND f.source_account_id < ?))))"
        )
        params.extend([c_time, c_time, c_id, c_id, c_acc])

    where_sql = " AND ".join(where)
    rows = connection.execute(
        f"""
        SELECT f.favorite_id, f.source_account_id, f.fav_type, f.type_label, f.category,
               f.title, f.summary, f.source_display_name, f.source_url, f.favorited_at,
               f.source_conversation_uid, f.source_message_key, f.source_deleted_at,
               f.tags_json,
               (SELECT COUNT(*) FROM archive_favorite_attachments att
                WHERE att.archive_id = f.archive_id AND att.source_account_id = f.source_account_id
                  AND att.favorite_id = f.favorite_id AND att.kind != 'html') AS att_count,
               (SELECT COUNT(*) FROM archive_favorite_attachments att
                WHERE att.archive_id = f.archive_id AND att.source_account_id = f.source_account_id
                  AND att.favorite_id = f.favorite_id AND att.kind != 'html'
                  AND att.cache_status != 'ready') AS uncached_count,
               EXISTS (SELECT 1 FROM archive_favorite_articles art
                       WHERE art.archive_id = f.archive_id AND art.source_account_id = f.source_account_id
                         AND art.favorite_id = f.favorite_id AND art.status = 'ready') AS has_art
        FROM archive_favorites f
        WHERE {where_sql}
        ORDER BY f.favorited_at DESC, f.favorite_id DESC, f.source_account_id DESC
        LIMIT ?
        """,  # noqa: S608
        [*params, clamped + 1],
    ).fetchall()

    has_more = len(rows) > clamped
    page_rows = rows[:clamped]
    items = tuple(
        StoredFavoriteSummary(
            id=str(row["favorite_id"]),
            source_account_id=str(row["source_account_id"]),
            fav_type=int(row["fav_type"]),
            type_label=str(row["type_label"]),
            category=str(row["category"]),
            title=str(row["title"]),
            summary=str(row["summary"]),
            source_display_name=(
                str(row["source_display_name"]) if row["source_display_name"] is not None else None
            ),
            source_url=str(row["source_url"]) if row["source_url"] is not None else None,
            favorited_at=int(row["favorited_at"]),
            attachment_count=int(row["att_count"]),
            uncached_attachment_count=int(row["uncached_count"]),
            has_article_snapshot=bool(row["has_art"]),
            has_source_jump=(
                row["source_conversation_uid"] is not None
                and row["source_message_key"] is not None
            ),
            source_deleted=row["source_deleted_at"] is not None,
            tags=decode_tags_json(row["tags_json"]),
        )
        for row in page_rows
    )
    next_cursor = (
        _encode_cursor(
            int(page_rows[-1]["favorited_at"]),
            str(page_rows[-1]["favorite_id"]),
            str(page_rows[-1]["source_account_id"]),
        )
        if has_more and page_rows
        else None
    )
    return StoredFavoritePage(
        total_count=total_count,
        category_counts=category_counts,
        items=items,
        next_cursor=next_cursor,
        has_more=has_more,
        tag_counts=tag_counts,
    )


def _hydrate_detail(
    connection: sqlite3.Connection, row: sqlite3.Row
) -> StoredFavoriteDetail:
    archive_id = str(row["archive_id"])
    account_id = str(row["source_account_id"])
    fav_id = str(row["favorite_id"])
    att_rows = connection.execute(
        """
        SELECT attachment_id, ordinal, kind, data_id, file_name, mime_type, size,
               duration_ms, blob_id, thumb_blob_id, cache_status
        FROM archive_favorite_attachments
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        ORDER BY ordinal ASC, attachment_id ASC
        """,
        (archive_id, account_id, fav_id),
    ).fetchall()
    attachments = tuple(
        StoredFavoriteAttachment(
            attachment_id=str(a["attachment_id"]),
            ordinal=int(a["ordinal"]),
            kind=str(a["kind"]),
            data_id=str(a["data_id"]) if a["data_id"] is not None else None,
            file_name=str(a["file_name"]) if a["file_name"] is not None else None,
            mime_type=str(a["mime_type"]) if a["mime_type"] is not None else None,
            size=int(a["size"]) if a["size"] is not None else None,
            duration_ms=int(a["duration_ms"]) if a["duration_ms"] is not None else None,
            blob_id=str(a["blob_id"]) if a["blob_id"] is not None else None,
            thumb_blob_id=str(a["thumb_blob_id"]) if a["thumb_blob_id"] is not None else None,
            cache_status=str(a["cache_status"]),
        )
        for a in att_rows
    )
    art_row = connection.execute(
        """
        SELECT source_url, status, article_title, author, content_html_sanitized,
               content_text, failure_reason, fetched_at
        FROM archive_favorite_articles
        WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
        """,
        (archive_id, account_id, fav_id),
    ).fetchone()
    article = (
        StoredFavoriteArticle(
            source_url=str(art_row["source_url"]),
            status=str(art_row["status"]),
            article_title=str(art_row["article_title"]) if art_row["article_title"] is not None else None,
            author=str(art_row["author"]) if art_row["author"] is not None else None,
            content_html_sanitized=(
                str(art_row["content_html_sanitized"])
                if art_row["content_html_sanitized"] is not None
                else None
            ),
            content_text=str(art_row["content_text"]) if art_row["content_text"] is not None else None,
            failure_reason=(
                str(art_row["failure_reason"]) if art_row["failure_reason"] is not None else None
            ),
            fetched_at=int(art_row["fetched_at"]),
        )
        if art_row is not None
        else None
    )
    return StoredFavoriteDetail(
        id=fav_id,
        source_account_id=account_id,
        fav_type=int(row["fav_type"]),
        type_label=str(row["type_label"]),
        category=str(row["category"]),
        title=str(row["title"]),
        summary=str(row["summary"]),
        content_text=str(row["content_text"]),
        note_html_sanitized=(
            str(row["note_html_sanitized"]) if row["note_html_sanitized"] is not None else None
        ),
        payload_json=str(row["payload_json"]) if row["payload_json"] is not None else None,
        source_display_name=(
            str(row["source_display_name"]) if row["source_display_name"] is not None else None
        ),
        source_url=str(row["source_url"]) if row["source_url"] is not None else None,
        favorited_at=int(row["favorited_at"]),
        updated_at=int(row["updated_at"]),
        source_deleted=row["source_deleted_at"] is not None,
        source_conversation_uid=(
            str(row["source_conversation_uid"])
            if row["source_conversation_uid"] is not None
            else None
        ),
        source_message_key=(
            str(row["source_message_key"]) if row["source_message_key"] is not None else None
        ),
        attachments=attachments,
        article_snapshot=article,
        tags=decode_tags_json(row["tags_json"]),
    )


def get_favorite_query(
    connection: sqlite3.Connection,
    archive_id: str,
    favorite_id: str,
    *,
    source_account_id: str | None = None,
) -> StoredFavoriteDetail | None:
    if source_account_id:
        row = connection.execute(
            """
            SELECT * FROM archive_favorites
            WHERE archive_id = ? AND source_account_id = ? AND favorite_id = ?
            """,
            (archive_id, source_account_id, favorite_id),
        ).fetchone()
    else:
        row = connection.execute(
            """
            SELECT * FROM archive_favorites
            WHERE archive_id = ? AND favorite_id = ?
            ORDER BY updated_at DESC, source_account_id ASC
            LIMIT 1
            """,
            (archive_id, favorite_id),
        ).fetchone()
    if row is None:
        return None
    return _hydrate_detail(connection, row)


def list_favorites_for_semantic_query(
    connection: sqlite3.Connection,
    archive_id: str,
    *,
    source_account_id: str | None = None,
    limit: int = 500,
) -> tuple[StoredFavoriteDetail, ...]:
    clamped = max(1, min(int(limit), 2000))
    if source_account_id:
        rows = connection.execute(
            """
            SELECT * FROM archive_favorites
            WHERE archive_id = ? AND source_account_id = ?
            ORDER BY favorited_at DESC, favorite_id DESC
            LIMIT ?
            """,
            (archive_id, source_account_id, clamped),
        ).fetchall()
    else:
        rows = connection.execute(
            """
            SELECT * FROM archive_favorites
            WHERE archive_id = ?
            ORDER BY favorited_at DESC, favorite_id DESC
            LIMIT ?
            """,
            (archive_id, clamped),
        ).fetchall()
    return tuple(_hydrate_detail(connection, row) for row in rows)


def _copy_favorite_row_to_account(
    connection: sqlite3.Connection,
    archive_id: str,
    *,
    src_account: str,
    dst_account: str,
    row: sqlite3.Row,
) -> None:
    """Copy a non-colliding favorite row (and its attachments & article) from src to dst."""
    fav_id = str(row["favorite_id"])
    connection.execute(
        """
        INSERT INTO archive_favorites (
            archive_id, source_account_id, favorite_id, fav_type, category,
            type_label, title, summary, content_text, note_html_sanitized,
            payload_json, source_conversation_uid, source_sender_uid,
            source_display_name, source_message_key, source_url,
            favorited_at, updated_at, source_deleted_at, content_hash, tags_json, synced_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            archive_id,
            dst_account,
            fav_id,
            int(row["fav_type"]),
            str(row["category"]),
            str(row["type_label"]),
            str(row["title"]),
            str(row["summary"]),
            str(row["content_text"]),
            row["note_html_sanitized"],
            row["payload_json"],
            row["source_conversation_uid"],
            row["source_sender_uid"],
            row["source_display_name"],
            row["source_message_key"],
            row["source_url"],
            int(row["favorited_at"]),
            int(row["updated_at"]),
            row["source_deleted_at"],
            str(row["content_hash"]),
            row["tags_json"],
            int(row["synced_at"]),
        ),
    )
    src_atts = _load_stored_attachments(connection, archive_id, src_account, fav_id)
    _merge_attachments_into_target(
        connection, archive_id, dst_account, fav_id, src_atts, same_favorite_id=True
    )
    src_art = _load_stored_article(connection, archive_id, src_account, fav_id)
    _merge_article_into_target(
        connection,
        archive_id,
        dst_account,
        fav_id,
        src_art,
        overwrite_ready_on_same_or_newer=False,
    )
    _delete_favorite_row(connection, archive_id, src_account, fav_id)


def merge_account_favorites_tx(
    connection: sqlite3.Connection,
    archive_id: str,
    *,
    loser: str,
    primary: str,
) -> int:
    """Merge loser account favorites, attachments, and article snapshots into primary.

    FK-safe under ``PRAGMA foreign_keys = ON``: matches both exact ``favorite_id`` and
    cross-device logical duplicates ``(fav_type, favorited_at, content_hash)``, preserves
    ready blobs and ready article snapshots monotonically regardless of merge order,
    promotes canonical ``fav_r_*`` IDs over legacy aliases, and deletes loser rows
    child-before-parent.
    """
    if not loser or not primary or loser == primary:
        return 0
    loser_rows = connection.execute(
        """
        SELECT * FROM archive_favorites
        WHERE archive_id = ? AND source_account_id = ?
        ORDER BY favorite_id ASC
        """,
        (archive_id, loser),
    ).fetchall()
    if not loser_rows:
        return 0

    for row in loser_rows:
        fav_id = str(row["favorite_id"])
        primary_matches = _find_matching_favorites(
            connection,
            archive_id,
            primary,
            favorite_id=fav_id,
            fav_type=int(row["fav_type"]),
            favorited_at=int(row["favorited_at"]),
            content_hash=str(row["content_hash"]),
        )
        if not primary_matches:
            _copy_favorite_row_to_account(
                connection, archive_id, src_account=loser, dst_account=primary, row=row
            )
            continue

        primary_has_canonical = any(
            is_canonical_remote_favorite_id(str(m["favorite_id"])) for m in primary_matches
        )
        if is_canonical_remote_favorite_id(fav_id) and not primary_has_canonical:
            # Loser holds a canonical fav_r_* while primary only holds legacy alias(es):
            # copy canonical row to primary, then fold all legacy primary aliases into it.
            _copy_favorite_row_to_account(
                connection, archive_id, src_account=loser, dst_account=primary, row=row
            )
            for p_row in primary_matches:
                p_id = str(p_row["favorite_id"])
                if p_id != fav_id:
                    _fold_stored_favorite_into_target(
                        connection,
                        archive_id,
                        src_account=primary,
                        src_fav_id=p_id,
                        dst_account=primary,
                        dst_fav_id=fav_id,
                    )
            continue

        # Otherwise keep the highest-ranked primary row as survivor and fold duplicates + loser.
        winner_primary = min(
            primary_matches,
            key=lambda r: _favorite_survivor_rank(connection, archive_id, primary, r),
        )
        winner_id = str(winner_primary["favorite_id"])
        for p_row in primary_matches:
            p_id = str(p_row["favorite_id"])
            if p_id != winner_id:
                _fold_stored_favorite_into_target(
                    connection,
                    archive_id,
                    src_account=primary,
                    src_fav_id=p_id,
                    dst_account=primary,
                    dst_fav_id=winner_id,
                )
        _fold_stored_favorite_into_target(
            connection,
            archive_id,
            src_account=loser,
            src_fav_id=fav_id,
            dst_account=primary,
            dst_fav_id=winner_id,
        )

    return len(loser_rows)


def deduplicate_account_favorites_tx(connection: sqlite3.Connection) -> int:
    """Fold same-account duplicate favorites sharing ``(fav_type, favorited_at, content_hash)``.

    Monotonically preserves ready attachments, ready article snapshots, source jumps,
    tags, and inline note image references while removing redundant duplicate rows.
    """
    dup_groups = connection.execute(
        """
        SELECT archive_id, source_account_id, fav_type, favorited_at, content_hash
        FROM archive_favorites
        WHERE content_hash <> ''
        GROUP BY archive_id, source_account_id, fav_type, favorited_at, content_hash
        HAVING COUNT(*) > 1
        ORDER BY archive_id ASC, source_account_id ASC, favorited_at ASC
        """
    ).fetchall()
    removed = 0
    for grp in dup_groups:
        archive_id = str(grp["archive_id"])
        account_id = str(grp["source_account_id"])
        rows = connection.execute(
            """
            SELECT * FROM archive_favorites
            WHERE archive_id = ? AND source_account_id = ?
              AND fav_type = ? AND favorited_at = ? AND content_hash = ?
            ORDER BY favorite_id ASC
            """,
            (
                archive_id,
                account_id,
                int(grp["fav_type"]),
                int(grp["favorited_at"]),
                str(grp["content_hash"]),
            ),
        ).fetchall()
        if len(rows) <= 1:
            continue
        winner = min(
            rows, key=lambda r: _favorite_survivor_rank(connection, archive_id, account_id, r)
        )
        winner_id = str(winner["favorite_id"])
        for row in rows:
            other_id = str(row["favorite_id"])
            if other_id == winner_id:
                continue
            if _fold_stored_favorite_into_target(
                connection,
                archive_id,
                src_account=account_id,
                src_fav_id=other_id,
                dst_account=account_id,
                dst_fav_id=winner_id,
            ):
                removed += 1
    return removed


def rehome_favorite_conversation_tx(
    connection: sqlite3.Connection,
    archive_id: str,
    *,
    loser: str,
    primary: str,
) -> int:
    """Rewrite favorite source_conversation_uid references from loser to primary conversation."""
    if not loser or not primary or loser == primary:
        return 0
    cursor = connection.execute(
        """
        UPDATE archive_favorites
        SET source_conversation_uid = ?
        WHERE archive_id = ? AND source_conversation_uid = ?
        """,
        (primary, archive_id, loser),
    )
    return int(cursor.rowcount)


def has_unreconciled_merged_favorites(connection: sqlite3.Connection) -> bool:
    """Fast read-only probe for stranded or duplicated favorites requiring startup self-heal."""
    if connection.execute("SELECT 1 FROM archive_favorites LIMIT 1").fetchone() is None:
        return False
    acct_hit = connection.execute(
        """
        SELECT 1
        FROM archive_account_links AS l
        WHERE l.source_account_id <> l.primary_account_id
          AND EXISTS (
              SELECT 1 FROM archive_favorites AS f
              WHERE f.archive_id = l.archive_id AND f.source_account_id = l.source_account_id
          )
        LIMIT 1
        """
    ).fetchone()
    if acct_hit is not None:
        return True
    dup_hit = connection.execute(
        """
        SELECT 1
        FROM archive_favorites
        WHERE content_hash <> ''
        GROUP BY archive_id, source_account_id, fav_type, favorited_at, content_hash
        HAVING COUNT(*) > 1
        LIMIT 1
        """
    ).fetchone()
    if dup_hit is not None:
        return True
    conv_hit = connection.execute(
        """
        SELECT 1
        FROM archive_favorites AS f
        JOIN archive_conversation_links AS l
          ON l.archive_id = f.archive_id AND l.conversation_id = f.source_conversation_uid
        WHERE f.source_conversation_uid IS NOT NULL
          AND l.conversation_id <> l.primary_conversation_id
        LIMIT 1
        """
    ).fetchone()
    return conv_hit is not None


def reconcile_merged_favorites_tx(connection: sqlite3.Connection) -> tuple[int, int, int]:
    """Idempotently self-heal stranded and cross-device duplicated favorites on startup."""
    moved_favorites = 0
    pairs = connection.execute(
        """
        SELECT l.archive_id, l.source_account_id, l.primary_account_id
        FROM archive_account_links AS l
        WHERE l.source_account_id <> l.primary_account_id
          AND EXISTS (
              SELECT 1 FROM archive_favorites AS f
              WHERE f.archive_id = l.archive_id AND f.source_account_id = l.source_account_id
          )
        ORDER BY l.archive_id ASC, l.source_account_id ASC
        """
    ).fetchall()
    for row in pairs:
        moved_favorites += merge_account_favorites_tx(
            connection,
            str(row["archive_id"]),
            loser=str(row["source_account_id"]),
            primary=str(row["primary_account_id"]),
        )
    deduplicated_favorites = deduplicate_account_favorites_tx(connection)
    conv_cursor = connection.execute(
        """
        UPDATE archive_favorites
        SET source_conversation_uid = (
            SELECT l.primary_conversation_id
            FROM archive_conversation_links AS l
            WHERE l.archive_id = archive_favorites.archive_id
              AND l.conversation_id = archive_favorites.source_conversation_uid
        )
        WHERE source_conversation_uid IS NOT NULL
          AND EXISTS (
              SELECT 1 FROM archive_conversation_links AS l
              WHERE l.archive_id = archive_favorites.archive_id
                AND l.conversation_id = archive_favorites.source_conversation_uid
                AND l.conversation_id <> l.primary_conversation_id
          )
        """
    )
    return moved_favorites, int(conv_cursor.rowcount), deduplicated_favorites

"""Bounded, data-driven offline HTML reader (single Vue IIFE) and ChatLab sidecars."""

from __future__ import annotations

import hashlib
import html
import json
import re
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Protocol, TextIO, cast
from urllib.parse import quote

from chat_archive.domain.app_card import card_from_json
from chat_archive.domain.errors import ArchiveError
from chat_archive.image_format import plain_image_format
from chat_archive.ports.transcription import LOW_CONFIDENCE_BELOW
from chat_archive.query import MESSAGE_ORDER_COLUMNS


class HtmlScope(Protocol):
    @property
    def title(self) -> str: ...

    @property
    def account_id(self) -> str: ...

    @property
    def attachment_kinds(self) -> tuple[str, ...]: ...


_PAGE_SIZE = 500
_TYPES = {
    "text": 0, "image": 1, "audio": 2, "video": 3, "file": 4, "emoji": 5,
    "link": 7, "quote": 25, "system": 80, "unknown": 99,
}
_CARD_TYPES = {
    "link": 7, "file": 4, "location": 8, "transfer": 21, "red_packet": 20,
    "merged_forward": 26, "record": 26, "mini_program": 24, "miniprogram": 24,
    "video_channel": 24, "quote": 25, "channel": 24, "redpacket": 20, "pat": 22,
    "voip": 23, "business_card": 27,
}
_EXTENSIONS = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif",
    "image/webp": ".webp", "audio/wav": ".wav", "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg", "video/mp4": ".mp4", "video/quicktime": ".mov",
    "application/pdf": ".pdf", "text/plain": ".txt", "application/zip": ".zip",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
}
_DOCUMENT_EXTENSIONS = set(_EXTENSIONS.values()) | {
    ".sql", ".csv", ".tsv", ".md", ".log", ".json", ".jsonl", ".yaml", ".yml", ".ini",
    ".doc", ".xls", ".ppt", ".rtf", ".odt", ".ods", ".odp", ".jpeg",
    ".7z", ".rar", ".tar", ".gz",
}
_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_DEVICE = re.compile(
    r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])",
    re.IGNORECASE,
)
_QUOTED_LABELS = {
    "merged_forward": "聊天记录",
    "record": "聊天记录",
    "file": "文件",
    "link": "链接",
    "quote": "引用",
    "miniprogram": "小程序",
    "channel": "视频号",
    "location": "位置",
    "business_card": "名片",
}


def _text(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _json(value: object) -> str:
    # Safe when embedded in classic <script> tags; never interpolate raw '<', '>' or line separators.
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _stem(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:24]


def _url(value: str) -> str:
    return "/".join(quote(part, safe="") for part in value.split("/"))


def _document_path(directory: Path, stem: str, name: str, fallback_suffix: str) -> Path:
    suffix = Path(name).suffix
    if suffix.lower() not in _DOCUMENT_EXTENSIONS:
        return directory / f"{stem}{fallback_suffix}"
    if (
        _INVALID_FILENAME.search(name)
        or len(name.encode("utf-8")) > 255
        or _WINDOWS_DEVICE.fullmatch(name.split(".", 1)[0].rstrip())
    ):
        return directory / f"{stem}{suffix}"
    return directory / stem / name


@cache
def _offline_reader_css() -> str:
    return (Path(__file__).with_name("offline_reader") / "offline-reader.css").read_text(
        encoding="utf-8"
    )


@cache
def _offline_reader_js() -> str:
    return (Path(__file__).with_name("offline_reader") / "offline-reader.iife.js").read_text(
        encoding="utf-8"
    )


def _strip_external_media_refs(card_dict: dict[str, object]) -> dict[str, object]:
    """Ensure offline cards never trigger external network requests for avatars or covers."""
    card_dict["cover_url"] = None
    card_dict["avatar_url"] = None
    quoted = card_dict.get("quoted")
    if isinstance(quoted, dict):
        _strip_external_media_refs(cast(dict[str, object], quoted))
    raw_items = card_dict.get("items")
    if isinstance(raw_items, (list, tuple)):
        cleaned_items: list[object] = []
        for entry in cast(list[object] | tuple[object, ...], raw_items):
            if not isinstance(entry, dict):
                cleaned_items.append(entry)
                continue
            item = cast(dict[str, object], entry)
            item["avatar_url"] = None
            item["avatar_ref"] = None
            item["avatar_blob_id"] = None
            nested = item.get("nested")
            if isinstance(nested, dict):
                _strip_external_media_refs(cast(dict[str, object], nested))
            reply = item.get("reply")
            if isinstance(reply, dict):
                _strip_external_media_refs(cast(dict[str, object], reply))
            cleaned_items.append(item)
        card_dict["items"] = cleaned_items
    return card_dict


def _parsed_app_card(row: sqlite3.Row) -> dict[str, object] | None:
    raw = row["app_card_json"]
    if not raw:
        return None
    parsed = card_from_json(str(raw))
    if parsed is None:
        return None
    return _strip_external_media_refs(cast(dict[str, object], asdict(parsed)))


def _quoted_card_summary(quoted: object) -> str | None:
    if not isinstance(quoted, dict):
        return None
    qcard = cast(dict[str, object], quoted)
    kind = str(qcard.get("kind") or "")
    label = _QUOTED_LABELS.get(kind)
    if label is None:
        return None
    title = str(qcard.get("title") or "").strip() or label
    if kind in {"merged_forward", "record"}:
        total = qcard.get("item_total")
        if isinstance(total, int) and total > 0:
            return f"[{label}] {title} · {total}条"
    return f"[{label}] {title}"


def _representation_note(representation: str) -> str | None:
    if representation == "png_static":
        return "微信专用图片已转为 PNG；动画仅保留静态画面。"
    if representation == "thumbnail":
        return "仅携带缩略图。"
    return None


class HtmlBundleWriter:
    """Streams bounded 500-message JSON pages for the unified Vue offline reader + ChatLab."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        root: Path,
        scope: HtmlScope,
        *,
        media_root: Path | None,
        resolve_media: Callable[[str, str], str | None] | None,
        allow_source_media_decode: bool = True,
        decode_source_image: Callable[[Path], bytes | None] | None = None,
    ) -> None:
        self.connection = connection
        self.root = root
        self.scope = scope
        self.media_root = media_root.resolve() if media_root is not None else None
        self.resolve_media = resolve_media
        self.allow_source_media_decode = allow_source_media_decode
        self.decode_source_image = decode_source_image
        for folder in ("附件", "ChatLab"):
            (root / folder).mkdir(exist_ok=True)
        self.spool = sqlite3.connect(root / ".index.sqlite")
        self.spool.execute(
            "CREATE TABLE search ("
            "conv_idx INTEGER, page INTEGER, dom_id TEXT, sender TEXT, text TEXT, timestamp INTEGER"
            ")"
        )
        self.spool.execute(
            "CREATE TABLE assets ("
            "source TEXT PRIMARY KEY, path TEXT, mime TEXT, representation TEXT, size INTEGER"
            ")"
        )
        self.conversations: list[dict[str, object]] = []
        self.conversation: str | None = None
        self.conv_index = -1
        self.conv_stem = ""
        self.conv_name = ""
        self.page_records: list[dict[str, object]] | None = None
        self.data: TextIO | None = None
        self.page_number = 0
        self.page_count = 0
        self.message_count = 0
        self.report = {"included": 0, "missing": 0, "excluded": 0}
        self._first_page_file = root / ".first-page.json"
        order = ", ".join(MESSAGE_ORDER_COLUMNS)
        self.connection.execute(
            "CREATE TEMP TABLE offline_reply_pages AS "
            f"SELECT id, (ROW_NUMBER() OVER (PARTITION BY conversation_id ORDER BY {order}) - 1) / ? + 1 AS page "
            "FROM messages",
            (_PAGE_SIZE,),
        )
        self.connection.execute(
            "CREATE UNIQUE INDEX offline_reply_page_id ON offline_reply_pages(id)"
        )
        att_cols = {
            str(r[1])
            for r in self.connection.execute("PRAGMA table_info(attachments)").fetchall()
        }
        self._has_att_duration_ms = "duration_ms" in att_cols
        self._has_att_sha256 = "sha256" in att_cols
        vt_cols = {
            str(r[1])
            for r in self.connection.execute("PRAGMA table_info(voice_transcripts)").fetchall()
        }
        self._has_voice_transcripts = self._has_att_sha256 and {
            "sha256",
            "text",
            "status",
            "engine",
            "confidence",
            "failure_code",
        }.issubset(vt_cols)

    def __enter__(self) -> HtmlBundleWriter:
        return self

    def __exit__(self, *_args: object) -> None:
        self.page_records = None
        if self.data is not None:
            self.data.close()
            self.data = None
        self.spool.close()
        (self.root / ".index.sqlite").unlink(missing_ok=True)
        self._first_page_file.unlink(missing_ok=True)

    def _close_conversation(self) -> None:
        if self.page_records is not None:
            self._close_page()
        if self.data is not None:
            self.data.close()
            self.data = None

    def _open_page(self) -> None:
        self.page_number += 1
        self.page_count = 0
        self.page_records = []
        self.conversations[self.conv_index]["pages"] = self.page_number

    def _close_page(self) -> None:
        assert self.page_records is not None
        payload = _json(self.page_records)
        self.page_records = None
        if self.conv_index == 0 and self.page_number == 1:
            self._first_page_file.write_text(payload, encoding="utf-8")
        else:
            pages_dir = self.root / "data" / "pages"
            pages_dir.mkdir(parents=True, exist_ok=True)
            page_file = pages_dir / f"{self.conv_stem}-{self.page_number}.js"
            page_file.write_text("window.__LJ_PAGE__=" + payload + ";", encoding="utf-8")

    def add(self, row: sqlite3.Row) -> None:
        conversation = str(row["conversation_id"])
        timestamp = int(row["created_at"])
        if conversation != self.conversation:
            self._close_conversation()
            self.conversation = conversation
            self.conv_index += 1
            self.conv_stem = _stem(conversation)
            meta = self.connection.execute(
                "SELECT display_name, is_group, conversation_uid "
                "FROM conversations WHERE id=? AND source_account_id=?",
                (conversation, self.scope.account_id),
            ).fetchone()
            self.conv_name = str(meta["display_name"]) if meta else "聊天记录"
            self.conversations.append(
                {
                    "idx": self.conv_index,
                    "stem": self.conv_stem,
                    "name": self.conv_name,
                    "is_group": bool(meta["is_group"]) if meta and meta["is_group"] is not None else False,
                    "pages": 0,
                    "count": 0,
                    "first_at": timestamp,
                    "last_at": timestamp,
                }
            )
            self.page_number = 0
            self.data = (self.root / "ChatLab" / f"{self.conv_stem}.jsonl").open(
                "w", encoding="utf-8"
            )
            metadata: dict[str, object] = {
                "name": self.conv_name,
                "platform": "wechat",
                "type": "group" if meta and meta["is_group"] else "private",
            }
            if meta and meta["is_group"] and meta["conversation_uid"]:
                metadata["groupId"] = str(meta["conversation_uid"])
            owners = self.connection.execute(
                "SELECT DISTINCT sender_uid FROM messages "
                "WHERE conversation_id=? AND is_self=1 AND sender_uid<>'' LIMIT 2",
                (conversation,),
            ).fetchall()
            if len(owners) == 1:
                metadata["ownerId"] = str(owners[0][0])
            self.data.write(
                _json(
                    {
                        "_type": "header",
                        "chatlab": {
                            "version": "0.0.2",
                            "exportedAt": int(datetime.now(UTC).timestamp()),
                            "generator": "chat-archive",
                        },
                        "meta": metadata,
                    }
                )
                + "\n"
            )
            self._open_page()
        elif self.page_count == _PAGE_SIZE:
            self._close_page()
            self._open_page()

        assert self.page_records is not None and self.data is not None
        sender = str(row["sender_uid"] or "unknown")
        name = str(row["sender_display_name"] or ("我" if row["is_self"] else "未知发送人"))
        app_card = _parsed_app_card(row)
        card_kind = str(app_card.get("kind") or "") if app_card is not None else ""

        chatlab_msg: dict[str, object] = {
            "_type": "message",
            "sender": sender,
            "accountName": name,
            "timestamp": timestamp,
            "type": _CARD_TYPES.get(card_kind, _TYPES.get(str(row["message_type"]), 99)),
            "content": str(row["content_text"] or ""),
        }
        if row["source_message_id"]:
            chatlab_msg["platformMessageId"] = str(row["source_message_id"])
        if row["reply_to_id"]:
            reply = self.connection.execute(
                "SELECT source_message_id FROM messages "
                "WHERE id=? AND source_account_id=? AND conversation_id=?",
                (row["reply_to_id"], self.scope.account_id, conversation),
            ).fetchone()
            if reply and reply[0]:
                chatlab_msg["replyToMessageId"] = str(reply[0])
        self.data.write(_json(chatlab_msg) + "\n")

        dom_id = f"m-{_stem(str(row['id']))}"
        record = self._build_record(row, dom_id, app_card)
        self.page_records.append(record)

        search_text = str(row["content_text"] or "")
        if card_kind == "quote" and app_card is not None:
            subtitle = str(app_card.get("subtitle") or "")
            body = str(app_card.get("title") or "")
            combined = " ".join(part for part in (body, subtitle) if part).strip()
            if combined:
                search_text = combined
        msg_obj = record.get("message")
        if isinstance(msg_obj, dict):
            transcript_obj = cast(dict[str, object], msg_obj).get("transcript")
            if isinstance(transcript_obj, dict):
                t_text = str(cast(dict[str, object], transcript_obj).get("text") or "").strip()
                if t_text:
                    search_text = f"{search_text} {t_text}".strip() if search_text else t_text
        self.spool.execute(
            "INSERT INTO search VALUES(?,?,?,?,?,?)",
            (self.conv_index, self.page_number, dom_id, name, search_text, timestamp),
        )
        conv_meta = self.conversations[self.conv_index]
        conv_meta["count"] = int(cast(int, conv_meta["count"])) + 1
        conv_meta["last_at"] = timestamp
        self.page_count += 1
        self.message_count += 1

    def _build_record(
        self,
        row: sqlite3.Row,
        dom_id: str,
        app_card: dict[str, object] | None,
    ) -> dict[str, object]:
        msg_id = str(row["id"])
        card_kind = str(app_card.get("kind") or "") if app_card is not None else ""
        file_title = (
            str(app_card.get("title") or "文件") if app_card is not None else "文件"
        )
        is_file = card_kind == "file" or row["message_type"] == "file"

        dur_col = "duration_ms" if self._has_att_duration_ms else "NULL AS duration_ms"
        sha_col = "sha256" if self._has_att_sha256 else "NULL AS sha256"
        raw_attachments = self.connection.execute(
            "SELECT id,message_id,kind,cache_path,thumb_cache_path,cache_status,mime_type,file_name,"
            f"{dur_col},{sha_col} "
            "FROM attachments WHERE message_id=? ORDER BY id",
            (msg_id,),
        ).fetchall()

        attachment_summaries: list[dict[str, object]] = []
        assets: dict[str, dict[str, object]] = {}
        audio_sha256: str | None = None
        for att_row in raw_attachments:
            summary, asset = self._process_attachment(att_row, file_title=file_title)
            attachment_summaries.append(summary)
            assets[str(att_row["id"])] = asset
            if audio_sha256 is None and str(att_row["kind"]) == "audio" and att_row["sha256"]:
                audio_sha256 = str(att_row["sha256"])

        transcript_payload = self._resolve_voice_transcript(audio_sha256)

        if is_file and not any(str(item["kind"]) == "file" for item in raw_attachments):
            synthetic_id = f"missing_file_{_stem(msg_id)}"
            attachment_summaries.append(
                {
                    "id": synthetic_id,
                    "message_id": msg_id,
                    "kind": "file",
                    "file_name": file_title,
                    "mime_type": None,
                    "size": None,
                    "duration_ms": None,
                    "cache_status": "source_missing",
                    "failure_code": "OFFLINE_MISSING",
                    "attempt_count": 0,
                    "content_available": False,
                    "variant": None,
                }
            )
            assets[synthetic_id] = {"url": None, "path": None, "note": None}

        resolved_reply_to_id, reply_preview, reply_jump, reply_missing = self._resolve_reply(
            row, app_card
        )

        is_self_raw = row["is_self"]
        is_self_val: bool | None = None if is_self_raw is None else bool(is_self_raw)
        row_keys = set(row.keys())
        parse_status = str(row["parse_status"] or "parsed") if "parse_status" in row_keys else "parsed"
        sender_uid_raw = row["sender_uid"]
        sender_name_raw = row["sender_display_name"]

        message_payload: dict[str, object] = {
            "id": msg_id,
            "conversation_id": str(row["conversation_id"]),
            "sender_uid": str(sender_uid_raw) if sender_uid_raw else None,
            "sender_display_name": str(sender_name_raw) if sender_name_raw else None,
            "created_at": int(row["created_at"]),
            "message_type": str(row["message_type"] or "text"),
            "content_text": str(row["content_text"] or ""),
            "is_self": is_self_val,
            "reply_to_id": resolved_reply_to_id,
            "parse_status": parse_status,
            "attachments": attachment_summaries,
            "reply_preview": None,
            "app_card": app_card,
            "transcript": transcript_payload,
        }
        return {
            "dom_id": dom_id,
            "message": message_payload,
            "reply_preview": reply_preview,
            "reply_jump": reply_jump,
            "reply_missing": reply_missing,
            "assets": assets,
        }

    def _resolve_voice_transcript(self, sha256: str | None) -> dict[str, object] | None:
        if not self._has_voice_transcripts or not sha256:
            return None
        row = self.connection.execute(
            "SELECT text, status, engine, confidence, failure_code "
            "FROM voice_transcripts WHERE sha256=? LIMIT 1",
            (sha256,),
        ).fetchone()
        if row is None or row["status"] is None:
            return None
        confidence = row["confidence"]
        return {
            "text": str(row["text"] or ""),
            "status": str(row["status"]),
            "engine": str(row["engine"] or ""),
            "low_confidence": (
                confidence is not None and float(confidence) < LOW_CONFIDENCE_BELOW
            ),
            "failure_code": (
                str(row["failure_code"]) if row["failure_code"] is not None else None
            ),
        }

    def _resolve_reply(
        self,
        row: sqlite3.Row,
        app_card: dict[str, object] | None,
    ) -> tuple[str | None, dict[str, object] | None, dict[str, object] | None, bool]:
        card_kind = str(app_card.get("kind") or "") if app_card is not None else ""
        reply_id = row["reply_to_id"]
        if card_kind != "quote" and not reply_id:
            return None, None, None, False

        original = (
            self.connection.execute(
                "SELECT m.sender_display_name, m.is_self, m.content_text, p.page "
                "FROM messages m JOIN offline_reply_pages p ON p.id=m.id "
                "WHERE m.id=? AND m.source_account_id=? AND m.conversation_id=?",
                (reply_id, self.scope.account_id, row["conversation_id"]),
            ).fetchone()
            if reply_id
            else None
        )
        quoted_summary = (
            _quoted_card_summary(app_card.get("quoted")) if app_card is not None else None
        )
        if original is None:
            return None, None, None, True

        orig_sender = str(
            original["sender_display_name"] or ("我" if original["is_self"] == 1 else "对方")
        ).strip()
        orig_body = quoted_summary or str(original["content_text"] or "").strip() or "原消息"
        reply_preview: dict[str, object] = {
            "senderName": orig_sender,
            "snippet": orig_body[:160],
            "media": None,
        }
        reply_jump: dict[str, object] = {
            "conv_idx": self.conv_index,
            "page": int(original["page"]),
            "dom_id": f"m-{_stem(str(reply_id))}",
        }
        return str(reply_id), reply_preview, reply_jump, False

    def _target(self, cache_path: str | None) -> Path | None:
        if self.media_root is None or not cache_path:
            return None
        relative = Path(cache_path)
        if relative.is_absolute() or ".." in relative.parts:
            return None
        path = (self.media_root / relative).resolve()
        return path if path.is_relative_to(self.media_root) and path.is_file() else None

    def _process_attachment(
        self,
        row: sqlite3.Row,
        *,
        file_title: str,
    ) -> tuple[dict[str, object], dict[str, object]]:
        kind = str(row["kind"])
        norm_kind = kind if kind in {"image", "emoji", "audio", "video", "file"} else "unknown"
        identifier = str(row["id"])
        msg_id = str(row["message_id"])
        file_name = str(row["file_name"] or (file_title if kind == "file" else "")) or None
        raw_dur = row["duration_ms"]
        duration_ms = int(raw_dur) if raw_dur is not None else None
        selected = kind in self.scope.attachment_kinds

        if not selected:
            self.report["excluded"] += 1
            cover = self._target(row["thumb_cache_path"]) if kind == "video" else None
            if cover is not None:
                cover_mime = "image/jpeg"
                cover_ext = cover.suffix.lower()
                try:
                    with cover.open("rb") as probe:
                        detected_cover = plain_image_format(probe.read(16))
                    if detected_cover is not None:
                        cover_ext, cover_mime = detected_cover
                    elif cover_ext in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
                        cover_mime = {
                            ".jpg": "image/jpeg",
                            ".jpeg": "image/jpeg",
                            ".png": "image/png",
                            ".webp": "image/webp",
                            ".gif": "image/gif",
                        }[cover_ext]
                    else:
                        cover_ext = ".bin"
                    target = self.root / "附件" / f"{_stem(identifier)}-cover{cover_ext}"
                    shutil.copyfile(cover, target)
                    cover_size = target.stat().st_size
                except OSError:
                    target = None
                    cover_size = None
                if target is not None:
                    rel_path = target.relative_to(self.root).as_posix()
                    return (
                        {
                            "id": identifier,
                            "message_id": msg_id,
                            "kind": "image",
                            "file_name": file_name or "视频封面",
                            "mime_type": cover_mime,
                            "size": cover_size,
                            "duration_ms": None,
                            "cache_status": "ready",
                            "failure_code": None,
                            "attempt_count": 0,
                            "content_available": True,
                            "variant": "thumbnail",
                        },
                        {"url": _url(rel_path), "path": None, "note": "视频文件未选择，仅携带封面"},
                    )
            return (
                {
                    "id": identifier,
                    "message_id": msg_id,
                    "kind": norm_kind,
                    "file_name": file_name,
                    "mime_type": str(row["mime_type"]) if row["mime_type"] else None,
                    "size": None,
                    "duration_ms": duration_ms,
                    "cache_status": "unsupported",
                    "failure_code": "OFFLINE_EXCLUDED",
                    "attempt_count": 0,
                    "content_available": False,
                    "variant": None,
                },
                {"url": None, "path": None, "note": None},
            )

        family = "image" if kind in {"image", "emoji"} else kind
        source = str(row["cache_path"] or row["thumb_cache_path"] or identifier)
        key = _json((family, source, file_name if kind == "file" else None))
        cached = self.spool.execute(
            "SELECT path,mime,representation,size FROM assets WHERE source=?",
            (key,),
        ).fetchone()
        if cached is not None and row["cache_status"] in {"ready", "evicted", "discovered"}:
            self.report["included"] += 1
            return self._available_attachment(
                identifier=identifier,
                msg_id=msg_id,
                kind=norm_kind,
                file_name=file_name,
                relative_path=str(cached[0]),
                mime=str(cached[1]),
                representation=str(cached[2]),
                size=int(cached[3]) if cached[3] is not None else None,
                duration_ms=duration_ms,
            )

        target = self._target(row["cache_path"]) if row["cache_status"] == "ready" else None
        if (
            target is None
            and self.resolve_media is not None
            and row["cache_status"] in {"ready", "evicted", "discovered"}
        ):
            try:
                target = self._target(self.resolve_media(self.scope.account_id, identifier))
            except (ArchiveError, OSError):
                target = None
        if target is None and kind in {"image", "emoji"}:
            target = self._target(row["thumb_cache_path"])
        if target is None:
            self.report["missing"] += 1
            return self._missing_attachment(
                identifier=identifier,
                msg_id=msg_id,
                kind=norm_kind,
                file_name=file_name,
                mime_type=str(row["mime_type"]) if row["mime_type"] else None,
                duration_ms=duration_ms,
            )

        mime = str(row["mime_type"] or "").split(";")[0].lower()
        converted: bytes | None = None
        used_thumbnail = target == self._target(row["thumb_cache_path"])
        with target.open("rb") as probe:
            signature = probe.read(16)
        if kind in {"image", "emoji"}:
            detected = plain_image_format(signature)
            if detected is not None:
                mime = detected[1]
        if signature.startswith(b"RIFF") and signature[8:12] == b"WAVE":
            mime = "audio/wav"
        elif signature.startswith(b"OggS"):
            mime = "audio/ogg"
        elif signature.startswith(b"ID3") or (
            len(signature) > 1 and signature[0] == 255 and signature[1] & 224 == 224
        ):
            mime = "audio/mpeg" if kind == "audio" else mime
        elif signature[4:8] == b"ftyp":
            mime = "video/mp4" if kind == "video" else mime

        if kind != "file" and signature.startswith(b"wxgf"):
            converted = (
                self.decode_source_image(target)
                if self.allow_source_media_decode and self.decode_source_image is not None
                else None
            )
            if converted is None:
                thumbnail = self._target(row["thumb_cache_path"])
                thumbnail_mime: str | None = None
                if thumbnail is not None:
                    with thumbnail.open("rb") as probe:
                        detected = plain_image_format(probe.read(16))
                        if detected is not None:
                            thumbnail_mime = detected[1]
                if thumbnail is not None and thumbnail_mime is not None:
                    target = thumbnail
                    mime = thumbnail_mime
                    used_thumbnail = True
                elif not self.allow_source_media_decode:
                    mime = "image/x-wxgf"
                else:
                    self.report["missing"] += 1
                    return self._missing_attachment(
                        identifier=identifier,
                        msg_id=msg_id,
                        kind=norm_kind,
                        file_name=file_name,
                        mime_type=mime or None,
                    )
            else:
                detected_converted = plain_image_format(converted[:16])
                mime = detected_converted[1] if detected_converted is not None else "image/png"

        suffix = ".wxgf" if mime == "image/x-wxgf" else _EXTENSIONS.get(mime, ".bin")
        directory = self.root / "附件"
        stem = _stem(identifier)
        destination = (
            _document_path(directory, stem, file_name or "文件", suffix)
            if kind == "file"
            else directory / f"{stem}{suffix}"
        )
        try:
            if destination.parent != directory:
                destination.parent.mkdir(exist_ok=True)
            if converted is None:
                shutil.copyfile(target, destination)
            else:
                destination.write_bytes(converted)
            size_bytes = destination.stat().st_size
        except OSError:
            self.report["missing"] += 1
            return self._missing_attachment(
                identifier=identifier,
                msg_id=msg_id,
                kind=norm_kind,
                file_name=file_name,
                mime_type=mime or None,
            )

        self.report["included"] += 1
        relative_path = destination.relative_to(self.root).as_posix()
        representation = (
            "thumbnail"
            if used_thumbnail
            else "wxgf_animated"
            if converted is not None and mime in {"image/webp", "image/gif"}
            else "png_static"
            if converted is not None
            else "original"
        )
        self.spool.execute(
            "INSERT OR REPLACE INTO assets VALUES(?,?,?,?,?)",
            (key, relative_path, mime, representation, size_bytes),
        )
        return self._available_attachment(
            identifier=identifier,
            msg_id=msg_id,
            kind=norm_kind,
            file_name=file_name,
            relative_path=relative_path,
            mime=mime,
            representation=representation,
            size=size_bytes,
            duration_ms=duration_ms,
        )

    @staticmethod
    def _missing_attachment(
        *,
        identifier: str,
        msg_id: str,
        kind: str,
        file_name: str | None,
        mime_type: str | None,
        duration_ms: int | None = None,
    ) -> tuple[dict[str, object], dict[str, object]]:
        return (
            {
                "id": identifier,
                "message_id": msg_id,
                "kind": kind,
                "file_name": file_name,
                "mime_type": mime_type,
                "size": None,
                "duration_ms": duration_ms,
                "cache_status": "source_missing",
                "failure_code": "OFFLINE_MISSING",
                "attempt_count": 0,
                "content_available": False,
                "variant": None,
            },
            {"url": None, "path": None, "note": None},
        )

    @staticmethod
    def _available_attachment(
        *,
        identifier: str,
        msg_id: str,
        kind: str,
        file_name: str | None,
        relative_path: str,
        mime: str,
        representation: str,
        size: int | None,
        duration_ms: int | None = None,
    ) -> tuple[dict[str, object], dict[str, object]]:
        render_kind = kind
        effective_file_name = file_name
        # Remote archives keep raw .wxgf untouched (never decoded server-side); browsers cannot
        # display image/x-wxgf in <img>, so treat it as a downloadable file artifact rather than
        # a broken image tile.
        if kind in {"image", "emoji"} and mime == "image/x-wxgf":
            render_kind = "file"
            if not effective_file_name:
                effective_file_name = (
                    "微信专用表情.wxgf" if kind == "emoji" else "微信专用图片.wxgf"
                )
        return (
            {
                "id": identifier,
                "message_id": msg_id,
                "kind": render_kind,
                "file_name": effective_file_name,
                "mime_type": mime or None,
                "size": size,
                "duration_ms": duration_ms,
                "cache_status": "ready",
                "failure_code": None,
                "attempt_count": 0,
                "content_available": True,
                "variant": "thumbnail" if representation == "thumbnail" else "original",
            },
            {
                "url": _url(relative_path),
                "path": relative_path if render_kind == "file" else None,
                "note": _representation_note(representation),
            },
        )

    def _build_search_index(self) -> tuple[list[list[object]] | None, int]:
        cursor = self.spool.execute(
            "SELECT conv_idx, page, dom_id, sender, text, timestamp FROM search"
        )
        if self.message_count <= _PAGE_SIZE:
            return [list(row) for row in cursor.fetchall()], 0
        search_dir = self.root / "data" / "search"
        search_dir.mkdir(parents=True, exist_ok=True)
        part = 0
        while rows := cursor.fetchmany(_PAGE_SIZE):
            (search_dir / f"{part}.js").write_text(
                "window.__LJ_SEARCH_CHUNK__=" + _json([list(row) for row in rows]) + ";",
                encoding="utf-8",
            )
            part += 1
        return None, part

    def finish(self) -> None:
        self._close_conversation()
        self.spool.commit()
        (self.root / "report.json").write_text(
            _json({**self.report, "message_count": self.message_count}), encoding="utf-8"
        )
        inline_search, search_parts = self._build_search_index()

        multi = len(self.conversations) > 1
        first_conv = self.conversations[0] if self.conversations else None
        raw_title = (self.scope.title or "").strip()
        doc_title = (
            raw_title
            if raw_title and raw_title != "聊天记录"
            else (
                str(first_conv["name"])
                if first_conv is not None and not multi
                else "聊天记录"
            )
        )

        meta_payload: dict[str, object] = {
            "schema": "offline-html.v3",
            "title": doc_title,
            "defaultTheme": "xuan-paper",
            "pageSize": _PAGE_SIZE,
            "totalMessages": self.message_count,
            "searchParts": search_parts,
            "conversations": self.conversations,
        }
        if inline_search is not None:
            meta_payload["inlineSearch"] = inline_search

        css = _offline_reader_css()
        js = _offline_reader_js()
        with (self.root / "打开聊天记录.html").open("w", encoding="utf-8") as stream:
            stream.write(
                '<!doctype html><html lang="zh-CN" data-theme="xuan-paper" data-color-scheme="light">'
                '<head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width,initial-scale=1">'
                '<meta name="referrer" content="no-referrer">'
                f"<title>{_text(doc_title)}</title>"
                f"<style>{css}</style></head><body>"
                '<div id="app"></div>'
                '<noscript><p style="padding:24px;text-align:center;font-family:sans-serif">'
                "请启用浏览器的 JavaScript 以查看此离线聊天记录归档。</p></noscript>"
                f"<script>window.__LJ_EXPORT__={_json(meta_payload)};window.__LJ_INITIAL_PAGE__="
            )
            if self._first_page_file.is_file():
                with self._first_page_file.open("r", encoding="utf-8") as first_page:
                    shutil.copyfileobj(first_page, stream)
            else:
                stream.write("[]")
            stream.write(f";</script><script>{js}</script></body></html>")


def write_html_bundle(
    connection: sqlite3.Connection,
    root: Path,
    scope: HtmlScope,
    chunks: Iterable[list[sqlite3.Row]],
    *,
    media_root: Path | None,
    resolve_media: Callable[[str, str], str | None] | None,
    on_chunk: Callable[[int], None] | None,
    on_stage: Callable[[str, int], None] | None = None,
    allow_source_media_decode: bool = True,
    decode_source_image: Callable[[Path], bytes | None] | None = None,
) -> int:
    with HtmlBundleWriter(
        connection,
        root,
        scope,
        media_root=media_root,
        resolve_media=resolve_media,
        allow_source_media_decode=allow_source_media_decode,
        decode_source_image=decode_source_image,
    ) as writer:
        last_report = time.monotonic()
        for chunk in chunks:
            for row in chunk:
                writer.add(row)
                if (
                    on_chunk is not None
                    and writer.message_count % 25 == 0
                    and time.monotonic() - last_report >= 0.5
                ):
                    on_chunk(writer.message_count)
                    last_report = time.monotonic()
            writer.spool.commit()
            if on_chunk is not None:
                on_chunk(writer.message_count)
                last_report = time.monotonic()
        if on_stage is not None:
            on_stage("search", writer.message_count)
        writer.finish()
        return writer.message_count

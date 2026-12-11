"""Shared pre-enqueue content-quality hard gates.

Three gates guard every entry point that can put a piece of content into a
real publish queue:

* ``IMAGE_SET_MIN_5_REQUIRED``      – image posts need at least 5 valid images.
* ``DUPLICATE_MEDIA_SHA256``        – the same media was already queued or
  published for this account within the last 30 days.
* ``SMOKE_TEST_PUBLISH_FORBIDDEN``  – smoke/live-test copy must never be
  published for real.

The pure helpers at the top of this module are deliberately dependency free so
that the desktop hub and the ``wangpo-autopilot`` worker share exactly the same
normalisation, thresholds and reason codes.  The ``*_for_account`` helpers open
the SQLite database read-only (``?mode=ro``); tests always use a temporary DB.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence
from urllib.parse import quote

# ── Public reason codes (must stay identical to wangpo/content_gate.py) ──────
REASON_IMAGE_SET_MIN_5_REQUIRED = "IMAGE_SET_MIN_5_REQUIRED"
REASON_DUPLICATE_MEDIA_SHA256 = "DUPLICATE_MEDIA_SHA256"
REASON_SMOKE_TEST_PUBLISH_FORBIDDEN = "SMOKE_TEST_PUBLISH_FORBIDDEN"

# ── Shared constants ─────────────────────────────────────────────────────────
MIN_IMAGE_COUNT = 5
DUPLICATE_WINDOW_DAYS = 30
DUPLICATE_WINDOW = timedelta(days=DUPLICATE_WINDOW_DAYS)

#: Canonical genres that are image sets.
IMAGE_SET_GENRES = frozenset({"xhs_cards", "wechat_mp_images"})

#: Every accepted spelling for an image-set genre.  The first token of every
#: value is the canonical name used by ``canonical_genre``.
GENRE_ALIASES: dict[str, tuple[str, ...]] = {
    "xhs_cards": (
        "xhs_cards", "xhs_card", "xhs_images", "xhs_image", "xhs_image_set",
        "xhs_note_images", "xhs_pic", "xiaohongshu", "xiaohongshu_cards",
        "xiaohongshu_images", "xiaohongshu_image_set", "redbook", "redbook_cards",
        "redbook_images", "rednote_cards", "rednote_images",
        "rednote_image_set", "rednote_card", "小红书", "小红书图文", "小红书图卡",
        "小红书图片", "图文", "图卡",
    ),
    "wechat_mp_images": (
        "wechat_mp_images", "wechat_mp_image", "wechat_mp_image_set",
        "wechat_mp_pictures", "wechat_mp_pics", "wechat_mp", "wechat_images",
        "wechat_image", "wechat_image_set", "gzh_images", "gzh_image",
        "mp_images", "mp_image", "wechat_mp_tuce", "wechat_mp_xiaolvshu",
        "微信公众号", "公众号", "公众号图文", "公众号图片", "公众号图卡",
        "微信图文", "微信图片",
    ),
}

#: Values that are explicitly allowed to carry smoke-test copy.
SAFE_PUBLISH_ACTIONS = frozenset({"draft", "dry_run", "dryrun", "none"})

#: The exact term list is shared with the autopilot repo.
SMOKE_TEST_TERMS: tuple[str, ...] = (
    "实发压测",
    "全平台实发压测",
    "live publish test",
    "冒烟测试",
    "smoke test",
)

#: Dispatch-job states that count as already published or still queued.
EXISTING_DISPATCH_STATES: tuple[str, ...] = (
    "SUCCEEDED", "SCHEDULED", "DRAFT", "GATED",
)
#: Publish-task statuses that count as already published or still queued.
#: ``draft`` is intentionally excluded: it is a local, never-queued draft and
#: enqueueing it is the normal workflow.
EXISTING_PUBLISH_STATUSES: tuple[str, ...] = (
    "done", "pending", "publishing",
)

_IMAGE_ROLES = frozenset({"cover", "slide"})
_NON_IMAGE_ROLES = frozenset({"video", "audio", "subtitle", "thumbnail", "attachment"})
_IMAGE_EXTENSIONS = frozenset({
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".avif",
})
_HASH_CHUNK_BYTES = 1024 * 1024

_PLATFORM_IMAGE_GENRES = {
    ("xhs", "images"): "xhs_cards",
    ("rednote", "images"): "xhs_cards",
    ("wechat_mp", "images"): "wechat_mp_images",
}


@dataclass(frozen=True)
class GateViolation:
    """One failed gate with a stable machine reason code."""

    reason: str
    message: str

    def as_error(self) -> dict[str, str]:
        return {
            "code": self.reason,
            "reason": self.reason,
            "gate": "content_quality",
            "message": self.message,
        }


# ── Normalisation (pure) ─────────────────────────────────────────────────────

def _normalize_token(value: Any) -> str:
    """NFKC + lowercase + hyphen/whitespace collapse to underscores."""
    text = unicodedata.normalize("NFKC", str(value or "")).strip().lower()
    text = re.sub(r"[\s\-]+", "_", text)
    return re.sub(r"_+", "_", text).strip("_")


def _compact(value: Any) -> str:
    """NFKC + casefold + all whitespace removed (autopilot ``normalize_text``)."""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"\s+", "", text)


def _normalize_genre(value: Any) -> str:
    """Autopilot ``normalize_format``: separators ``- . /`` all become ``_``."""
    text = unicodedata.normalize("NFKC", str(value or "")).strip().casefold()
    text = re.sub(r"[\s\-./]+", "_", text)
    return re.sub(r"_+", "_", text).strip("_")


def canonical_genre(value: Any) -> str:
    """Return ``xhs_cards`` / ``wechat_mp_images`` or an empty string."""
    raw = unicodedata.normalize("NFKC", str(value or "")).strip()
    token = _normalize_genre(raw)
    compact = re.sub(r"\s+", "", raw).casefold()
    if not token:
        return ""
    for canonical, aliases in GENRE_ALIASES.items():
        if token == canonical or token in aliases:
            return canonical
    for canonical, aliases in GENRE_ALIASES.items():
        if compact == canonical or compact in aliases:
            return canonical
    return ""


def is_image_set_genre(value: Any) -> bool:
    return canonical_genre(value) in IMAGE_SET_GENRES


def is_publish_action(value: Any) -> bool:
    """Only the literal ``publish`` action opens the publish-only gates.

    ``draft``, ``dry-run`` and every other action pass gates 1 and 3 so local
    drafts and dry runs are never blocked.
    """
    return _normalize_token(value) == "publish"


def infer_genre(platform: Any, media_type: Any) -> str:
    """Map a direct-publish payload to the same genre vocabulary as L2/L3."""
    key = (_normalize_token(platform), _normalize_token(media_type))
    if key in _PLATFORM_IMAGE_GENRES:
        return _PLATFORM_IMAGE_GENRES[key]
    # ``xhs``/``rednote`` also accept ``image`` (singular) as a media type.
    if key[0] in {"xhs", "rednote"} and key[1] in {"image", "images", "image_set"}:
        return "xhs_cards"
    if key[0] in {"wechat_mp", "wechat"} and key[1] in {"image", "images", "image_set"}:
        return "wechat_mp_images"
    return ""


def match_smoke_test_term(*texts: Any) -> str:
    """Return the matched smoke-test term, or ``""`` when nothing matches.

    Normalisation matches the autopilot reference exactly: NFKC, casefold and
    all whitespace removed.  Underscores are intentionally *not* removed, so
    the explicit ``is_smoke_test`` flag remains the way to mark ``smoke_test``.
    """
    haystack = _compact("\n".join(str(text or "") for text in texts if text is not None))
    if not haystack:
        return ""
    for term in SMOKE_TEST_TERMS:
        if _compact(term) in haystack:
            return term
    return ""


def is_smoke_test_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    token = _normalize_token(value)
    return token in {"1", "true", "yes", "on", "smoke", "smoke_test"}


def variant_is_smoke_test(variant: Any, asset: Any = None) -> bool:
    """Read the explicit smoke-test marker from variant options / asset tags."""
    options: dict[str, Any] = {}
    raw_options = getattr(variant, "platform_options_json", "") or ""
    if isinstance(variant, dict):
        raw_options = variant.get("platform_options_json", raw_options)
    if isinstance(raw_options, str):
        try:
            parsed = json.loads(raw_options or "{}")
            if isinstance(parsed, dict):
                options = parsed
        except (TypeError, ValueError):
            options = {}
    elif isinstance(raw_options, dict):
        options = raw_options
    for key in ("is_smoke_test", "smoke_test", "is_live_publish_test"):
        if is_smoke_test_flag(options.get(key)):
            return True
    raw_tags = getattr(asset, "tags_json", "") if asset is not None else ""
    if isinstance(asset, dict):
        raw_tags = asset.get("tags_json", raw_tags)
    try:
        tags = json.loads(raw_tags or "[]")
    except (TypeError, ValueError):
        tags = []
    if isinstance(tags, list):
        for tag in tags:
            token = _normalize_token(tag)
            if token in {"smoke_test", "实发压测", "冒烟测试", "live_publish_test"}:
                return True
    return False


# ── Gate 1: image-set minimum ────────────────────────────────────────────────

def image_set_gate(
    genre: Any,
    publish_action: Any,
    image_count: int,
) -> Optional[GateViolation]:
    """Reject ``publish`` image posts with fewer than 5 valid images."""
    if not is_publish_action(publish_action):
        return None
    if not is_image_set_genre(genre):
        return None
    count = max(0, int(image_count or 0))
    if count >= MIN_IMAGE_COUNT:
        return None
    return GateViolation(
        REASON_IMAGE_SET_MIN_5_REQUIRED,
        f"图文发布至少需要 {MIN_IMAGE_COUNT} 张有效图片，当前仅 {count} 张",
    )


# ── Gate 3: smoke / live-test copy ───────────────────────────────────────────

def smoke_test_gate(
    publish_action: Any,
    title: Any = "",
    body: Any = "",
    *,
    is_smoke_test: bool = False,
    dry_run: bool = False,
) -> Optional[GateViolation]:
    """Reject real publishes whose title/body is clearly a smoke test."""
    if dry_run or _normalize_genre(publish_action) in SAFE_PUBLISH_ACTIONS:
        return None
    if is_smoke_test:
        term = "is_smoke_test"
    else:
        term = match_smoke_test_term(title, body)
    if not term:
        return None
    return GateViolation(
        REASON_SMOKE_TEST_PUBLISH_FORBIDDEN,
        f"测试内容禁止正式发布（命中「{term}」）；草稿 draft 与 dry-run 不受该门禁限制",
    )


# ── Gate 2: duplicate media within 30 days ──────────────────────────────────

def _normalize_hashes(hashes: Iterable[Any]) -> set[str]:
    result = set()
    for value in hashes or ():
        token = str(value or "").strip().lower()
        if token:
            result.add(token)
    return result


def duplicate_media_gate(
    candidate_hashes: Iterable[Any],
    existing_hashes: Iterable[Any],
) -> Optional[GateViolation]:
    """Reject when any candidate media hash already exists in the window."""
    candidate = _normalize_hashes(candidate_hashes)
    existing = _normalize_hashes(existing_hashes)
    overlap = sorted(candidate & existing)
    if not overlap:
        return None
    return GateViolation(
        REASON_DUPLICATE_MEDIA_SHA256,
        f"该账号近 {DUPLICATE_WINDOW_DAYS} 天已发或待发相同媒体"
        f"（sha256={overlap[0][:12]}…），禁止重复入队",
    )


def check_candidate(
    *,
    genre: Any = "",
    publish_action: Any = "publish",
    image_count: int = 0,
    title: Any = "",
    body: Any = "",
    is_smoke_test: bool = False,
    candidate_hashes: Iterable[Any] = (),
    existing_hashes: Iterable[Any] = (),
) -> list[GateViolation]:
    """Run all three pure gates and return every violation in a stable order."""
    violations: list[GateViolation] = []
    for violation in (
        image_set_gate(genre, publish_action, image_count),
        duplicate_media_gate(candidate_hashes, existing_hashes),
        smoke_test_gate(publish_action, title, body, is_smoke_test=is_smoke_test),
    ):
        if violation is not None:
            violations.append(violation)
    return violations


# ── Time helpers (aware/naive mixed inputs) ─────────────────────────────────

def parse_utc_naive(value: Any) -> Optional[datetime]:
    """Parse ISO / SQLite timestamps into a naive UTC datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            return None
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        parsed = None
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            for fmt in (
                "%Y-%m-%d %H:%M:%S.%f",
                "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d",
            ):
                try:
                    parsed = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
        if parsed is None:
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


# ── Media hashing / catalogue helpers ──────────────────────────────────────

def sha256_file(path: str | Path) -> str:
    """Stream a file through SHA-256 without loading it into memory."""
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as handle:
            for chunk in iter(lambda: handle.read(_HASH_CHUNK_BYTES), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def media_hashes_from_paths(paths: Iterable[Any]) -> set[str]:
    result: set[str] = set()
    for raw in paths or ():
        token = str(raw or "").strip()
        if not token:
            continue
        digest = sha256_file(token)
        if digest:
            result.add(digest)
    return result


def _default_vault_root() -> str:
    try:
        from app.api.vault import DEFAULT_VAULT_ROOT

        return DEFAULT_VAULT_ROOT
    except Exception:  # pragma: no cover - only when the API package is absent
        return str(Path.home() / "wangpo-vault")


def _resolve_media_path(rel_path: str, vault_root: str | None) -> Optional[Path]:
    token = str(rel_path or "").strip()
    if not token:
        return None
    path = Path(token).expanduser()
    if path.is_absolute():
        return path
    root = Path(vault_root or os.environ.get("WANGPO_VAULT_ROOT") or _default_vault_root())
    candidate = (root / path).resolve()
    try:
        if root.resolve() not in candidate.parents and candidate != root.resolve():
            return None
    except OSError:
        return None
    return candidate


def _media_is_image(media: Any) -> bool:
    """A catalogue row counts as an image unless its role/mime says otherwise."""
    role = _normalize_token(getattr(media, "role", ""))
    if role in _NON_IMAGE_ROLES:
        return False
    mime = str(getattr(media, "mime_type", "") or "").strip().lower()
    if mime.startswith("image/"):
        return True
    if role in _IMAGE_ROLES:
        return True
    suffix = Path(str(getattr(media, "rel_path", "") or "")).suffix.lower()
    return suffix in _IMAGE_EXTENSIONS


def _media_digest(session: Any, media: Any, vault_root: str | None) -> str:
    digest = str(getattr(media, "sha256", "") or "").strip().lower()
    if digest:
        return digest
    path = _resolve_media_path(getattr(media, "rel_path", ""), vault_root)
    if path is None:
        return ""
    return sha256_file(path)


def _variant_media_ids(variant: Any) -> list[int]:
    raw = getattr(variant, "media_file_ids_json", "") or ""
    if isinstance(variant, dict):
        raw = variant.get("media_file_ids_json", raw)
    try:
        values = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    result: list[int] = []
    for value in values if isinstance(values, list) else []:
        try:
            result.append(int(value))
        except (TypeError, ValueError):
            continue
    return result


def _media_rows_for_variant(session: Any, variant: Any) -> list[Any]:
    """Variant media ids plus every media row of the same asset (deduped by id)."""
    from app.models import ContentMediaFile
    from sqlmodel import select

    rows: list[Any] = []
    seen: set[int] = set()
    for media_id in _variant_media_ids(variant):
        media = session.get(ContentMediaFile, media_id)
        if media is not None and media.id not in seen:
            seen.add(media.id)
            rows.append(media)
    asset_id = getattr(variant, "asset_id", None)
    if asset_id is not None:
        for media in session.exec(
            select(ContentMediaFile).where(ContentMediaFile.asset_id == int(asset_id))
        ).all():
            if media.id not in seen:
                seen.add(media.id)
                rows.append(media)
    return rows


def _media_path_is_valid(media: Any, vault_root: str | None) -> bool:
    path = _resolve_media_path(getattr(media, "rel_path", ""), vault_root)
    if path is None:
        return False
    try:
        return path.is_file() and os.access(str(path), os.R_OK)
    except OSError:
        return False


def media_hashes_for_variant(
    session: Any,
    variant: Any,
    *,
    vault_root: str | None = None,
) -> set[str]:
    """Resolve a variant's media catalogue rows to SHA-256 digests."""
    hashes: set[str] = set()
    for media in _media_rows_for_variant(session, variant):
        digest = _media_digest(session, media, vault_root)
        if digest:
            hashes.add(digest)
    return hashes


def image_count_for_variant(
    session: Any,
    variant: Any,
    *,
    vault_root: str | None = None,
) -> int:
    """Count valid image rows: image-like, resolvable, existing and readable."""
    count = 0
    for media in _media_rows_for_variant(session, variant):
        if _media_is_image(media) and _media_path_is_valid(media, vault_root):
            count += 1
    return count


# ── Read-only database access ──────────────────────────────────────────────

def database_path_for_session(session: Any) -> str:
    """Return the on-disk SQLite path for a session, or ``""``."""
    try:
        bind = session.get_bind()
        url = bind.url
    except Exception:
        return ""
    if str(url.get_backend_name()) != "sqlite":
        return ""
    database = str(url.database or "")
    if not database or database == ":memory:":
        return ""
    return str(Path(database).expanduser().resolve())


@contextmanager
def readonly_sqlite(db_path: str):
    """Open SQLite with ``?mode=ro`` plus a belt-and-suspenders query-only guard."""
    uri = "file:" + quote(str(Path(db_path).resolve()), safe="/") + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=10.0)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        yield connection
    finally:
        connection.close()


def _has_table(connection: sqlite3.Connection, name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _json_list(raw: Any) -> list[Any]:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _catalog_hashes(
    connection: sqlite3.Connection,
    media_ids: Sequence[int],
    vault_root: str | None,
) -> set[str]:
    ids = [int(item) for item in media_ids]
    if not ids:
        return set()
    placeholders = ",".join("?" for _ in ids)
    try:
        rows = connection.execute(
            "SELECT id, rel_path, sha256, role, mime_type FROM content_media_file "
            f"WHERE id IN ({placeholders})",
            ids,
        ).fetchall()
    except sqlite3.Error:
        return set()
    hashes: set[str] = set()
    for row in rows:
        digest = str(row["sha256"] or "").strip().lower()
        if not digest:
            path = _resolve_media_path(str(row["rel_path"] or ""), vault_root)
            if path is not None:
                digest = sha256_file(path)
        if digest:
            hashes.add(digest)
    return hashes


def _variant_hashes_from_connection(
    connection: sqlite3.Connection,
    variant_id: Any,
    vault_root: str | None,
) -> set[str]:
    try:
        row = connection.execute(
            "SELECT media_file_ids_json, asset_id FROM content_variant WHERE id=?",
            (int(variant_id),),
        ).fetchone()
    except (TypeError, ValueError, sqlite3.Error):
        return set()
    if row is None:
        return set()
    media_ids: list[int] = []
    for value in _json_list(row["media_file_ids_json"]):
        try:
            media_ids.append(int(value))
        except (TypeError, ValueError):
            continue
    hashes = _catalog_hashes(connection, media_ids, vault_root)
    asset_id = row["asset_id"]
    if asset_id is not None:
        try:
            extra = connection.execute(
                "SELECT id, rel_path, sha256, role, mime_type FROM content_media_file "
                "WHERE asset_id=?",
                (int(asset_id),),
            ).fetchall()
        except (TypeError, ValueError, sqlite3.Error):
            extra = []
        extra_ids = [int(item["id"]) for item in extra]
        hashes |= _catalog_hashes(connection, extra_ids, vault_root)
    return hashes


def _publish_task_hashes_from_connection(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    vault_root: str | None,
) -> set[str]:
    hashes = media_hashes_from_paths(_json_list(row["media_json"]))
    try:
        variant_id = row["variant_id"]
    except (IndexError, KeyError):
        variant_id = None
    if variant_id:
        hashes |= _variant_hashes_from_connection(connection, variant_id, vault_root)
    return hashes


def _any_in_window(values: Sequence[Any], cutoff: datetime, until: datetime) -> bool:
    """Autopilot uses a symmetric ±window; mirror it exactly."""
    for value in values:
        parsed = parse_utc_naive(value)
        if parsed is not None and cutoff <= parsed <= until:
            return True
    return False


def existing_media_hashes_for_account(
    db_path: str,
    account_id: int,
    *,
    now: datetime | None = None,
    vault_root: str | None = None,
) -> set[str]:
    """Collect media digests of already-published/queued tasks for one account."""
    current = parse_utc_naive(now) or datetime.now(timezone.utc).replace(tzinfo=None)
    cutoff = current - DUPLICATE_WINDOW
    until = current + DUPLICATE_WINDOW
    hashes: set[str] = set()
    with readonly_sqlite(db_path) as connection:
        if _has_table(connection, "dispatch_job"):
            states = ",".join("?" for _ in EXISTING_DISPATCH_STATES)
            rows = connection.execute(
                "SELECT id, variant_id, publish_task_id, state, created_at, updated_at, "
                "published_at, scheduled_at FROM dispatch_job "
                f"WHERE account_id=? AND state IN ({states})",
                (int(account_id), *EXISTING_DISPATCH_STATES),
            ).fetchall()
            for row in rows:
                if not _any_in_window(
                    (
                        row["published_at"],
                        row["updated_at"],
                        row["created_at"],
                        row["scheduled_at"],
                    ),
                    cutoff,
                    until,
                ):
                    continue
                variant_id = row["variant_id"]
                if variant_id:
                    hashes |= _variant_hashes_from_connection(
                        connection, variant_id, vault_root
                    )
                task_id = row["publish_task_id"]
                if task_id and _has_table(connection, "publishtask"):
                    task = connection.execute(
                        "SELECT media_json, variant_id FROM publishtask WHERE id=?",
                        (int(task_id),),
                    ).fetchone()
                    if task is not None:
                        hashes |= _publish_task_hashes_from_connection(
                            connection, task, vault_root
                        )
        if _has_table(connection, "publishtask"):
            statuses = ",".join("?" for _ in EXISTING_PUBLISH_STATUSES)
            rows = connection.execute(
                "SELECT media_json, variant_id, status, created_at, done_at, scheduled_at "
                "FROM publishtask "
                f"WHERE account_id=? AND status IN ({statuses})",
                (int(account_id), *EXISTING_PUBLISH_STATUSES),
            ).fetchall()
            for row in rows:
                if not _any_in_window(
                    (row["done_at"], row["created_at"], row["scheduled_at"]),
                    cutoff,
                    until,
                ):
                    continue
                hashes |= _publish_task_hashes_from_connection(
                    connection, row, vault_root
                )
    return hashes


def duplicate_media_for_account(
    session: Any,
    account_id: int,
    candidate_hashes: Iterable[Any],
    *,
    now: datetime | None = None,
    vault_root: str | None = None,
) -> Optional[GateViolation]:
    """Gate 2 against on-disk tasks, opened read-only."""
    candidates = _normalize_hashes(candidate_hashes)
    if not candidates or not account_id:
        return None
    db_path = database_path_for_session(session)
    if not db_path:
        return None
    try:
        existing = existing_media_hashes_for_account(
            db_path, int(account_id), now=now, vault_root=vault_root
        )
    except (sqlite3.Error, OSError):
        # A read-only probe must not take the whole dispatch API down.
        return None
    return duplicate_media_gate(candidates, existing)


# ── Entry-point helpers (the only functions the API layer calls) ────────────

def check_variant_gates_for_account(
    session: Any,
    asset: Any,
    variant: Any,
    account: Any,
    *,
    publish_action: Any = "publish",
    is_smoke_test: bool = False,
    now: datetime | None = None,
    vault_root: str | None = None,
) -> list[GateViolation]:
    """Run all gates for one variant, binding gate 2 to the target account."""
    genre = canonical_genre(getattr(variant, "target_format", ""))
    candidate_hashes = media_hashes_for_variant(
        session, variant, vault_root=vault_root
    )
    existing = duplicate_media_violation_exists(
        session,
        int(getattr(account, "id", 0) or 0),
        candidate_hashes,
        now=now,
        vault_root=vault_root,
    )
    violations: list[GateViolation] = []
    image_violation = image_set_gate(
        genre, publish_action,
        image_count_for_variant(session, variant, vault_root=vault_root),
    )
    if image_violation:
        violations.append(image_violation)
    if existing is not None:
        violations.append(existing)
    smoke_violation = smoke_test_gate(
        publish_action,
        getattr(variant, "title", ""),
        getattr(variant, "body", ""),
        is_smoke_test=bool(is_smoke_test) or variant_is_smoke_test(variant, asset),
    )
    if smoke_violation:
        violations.append(smoke_violation)
    return violations


def duplicate_media_violation_exists(
    session: Any,
    account_id: int,
    candidate_hashes: Iterable[Any],
    *,
    now: datetime | None = None,
    vault_root: str | None = None,
) -> Optional[GateViolation]:
    """Alias kept explicit for readability at call sites."""
    return duplicate_media_for_account(
        session,
        account_id,
        candidate_hashes,
        now=now,
        vault_root=vault_root,
    )


def check_publish_payload_gates(
    session: Any,
    *,
    account_id: int,
    platform: Any,
    media_type: Any,
    publish_action: Any,
    title: Any = "",
    body: Any = "",
    media_paths: Sequence[Any] = (),
    is_smoke_test: bool = False,
    now: datetime | None = None,
    vault_root: str | None = None,
) -> list[GateViolation]:
    """Run all gates for the direct ``POST /api/publish`` creation path."""
    genre = infer_genre(platform, media_type)
    media_count = len([path for path in media_paths if str(path or "").strip()])
    candidate_hashes = media_hashes_from_paths(media_paths)
    return check_candidate(
        genre=genre,
        publish_action=publish_action,
        image_count=media_count,
        title=title,
        body=body,
        is_smoke_test=is_smoke_test,
        candidate_hashes=candidate_hashes,
        existing_hashes=_existing_for_candidate(
            session, account_id, candidate_hashes, now=now, vault_root=vault_root
        ),
    )


def _existing_for_candidate(
    session: Any,
    account_id: int,
    candidate_hashes: Iterable[Any],
    *,
    now: datetime | None,
    vault_root: str | None,
) -> set[str]:
    candidates = _normalize_hashes(candidate_hashes)
    if not candidates or not account_id:
        return set()
    db_path = database_path_for_session(session)
    if not db_path:
        return set()
    try:
        return existing_media_hashes_for_account(
            db_path, int(account_id), now=now, vault_root=vault_root
        )
    except (sqlite3.Error, OSError):
        return set()


__all__ = [
    "DUPLICATE_WINDOW_DAYS",
    "EXISTING_DISPATCH_STATES",
    "EXISTING_PUBLISH_STATUSES",
    "GENRE_ALIASES",
    "GateViolation",
    "IMAGE_SET_GENRES",
    "MIN_IMAGE_COUNT",
    "REASON_DUPLICATE_MEDIA_SHA256",
    "REASON_IMAGE_SET_MIN_5_REQUIRED",
    "REASON_SMOKE_TEST_PUBLISH_FORBIDDEN",
    "SMOKE_TEST_TERMS",
    "canonical_genre",
    "check_candidate",
    "check_publish_payload_gates",
    "check_variant_gates_for_account",
    "database_path_for_session",
    "duplicate_media_for_account",
    "duplicate_media_gate",
    "existing_media_hashes_for_account",
    "image_count_for_variant",
    "image_set_gate",
    "infer_genre",
    "is_image_set_genre",
    "is_publish_action",
    "match_smoke_test_term",
    "media_hashes_for_variant",
    "media_hashes_from_paths",
    "parse_utc_naive",
    "readonly_sqlite",
    "sha256_file",
    "smoke_test_gate",
    "variant_is_smoke_test",
]

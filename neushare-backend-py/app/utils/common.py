"""Shared helpers: datetime formatting and resource file-existence check.

The datetime wire format is frozen by the API contract the Vue and HarmonyOS
clients already parse (``yyyy-MM-ddTHH:mm:ss``); changing it breaks both clients.
"""
import json
import re
from datetime import datetime
from typing import Optional

from app.core.config import settings

_CAMEL_RE = re.compile(r"_([a-z])")
_TAG_SPLIT_RE = re.compile(r"[,，、;；\s]+")


def fmt_dt(dt: Optional[datetime]) -> Optional[str]:
    """ISO-8601 with a 'T' separator, e.g. ``2026-11-14T13:01:48``."""
    if not dt:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def file_exists(content_url: Optional[str]) -> bool:
    """External link (http/https) always exists; a local path is checked on disk.

    Path traversal is rejected: the target is resolved and must stay inside the
    uploads directory.
    """
    if not content_url:
        return False
    if content_url.startswith("http://") or content_url.startswith("https://"):
        return True
    upload_dir = settings.upload_dir
    try:
        target = (upload_dir / content_url).resolve()
        target.relative_to(upload_dir.resolve())  # raises ValueError if outside
    except (ValueError, OSError):
        return False
    return target.is_file()


def camelize(key: str) -> str:
    """snake_case -> camelCase (the JSON field naming the clients expect)."""
    return _CAMEL_RE.sub(lambda m: m.group(1).upper(), key)


def to_entity_dict(row: dict) -> dict:
    """Convert a snake_case DB row dict into a camelCase dict, formatting any
    datetime values. Used for endpoints that return raw entities (category, banner, ...).
    """
    out: dict = {}
    for k, v in row.items():
        out[camelize(k)] = fmt_dt(v) if isinstance(v, datetime) else v
    return out


def to_json_list(value) -> Optional[str]:
    """Normalize a list-ish field (``tags`` / ``imageUrls``) into a JSON array string.

    ``resource.tags`` / ``post.tags`` are MySQL JSON columns. Writing a plain
    comma-separated string into them raises 3140 "Invalid JSON text" — in the
    2026-12 live run that made every "teacher uploads a resource with tags"
    request fail with HTTP 500. Accept all three shapes clients actually send:

      * ``'["操作系统", "进程"]'``  → parsed and re-dumped (deduped)
      * ``'操作系统,进程,线程'``    → split on , ， 、 ; whitespace
      * ``['操作系统', '进程']``     → dumped directly
    """
    if value is None:
        return None
    if isinstance(value, (list, tuple, set)):
        return _dump_unique([str(x) for x in value])

    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        parsed = None
    if isinstance(parsed, list):
        return _dump_unique([str(x) for x in parsed])
    if isinstance(parsed, str):
        text = parsed
    return _dump_unique(_TAG_SPLIT_RE.split(text))


def _dump_unique(raw_items) -> Optional[str]:
    seen: set[str] = set()
    items = []
    for item in raw_items:
        item = str(item).strip()
        if item and item not in seen:
            seen.add(item)
            items.append(item)
    return json.dumps(items, ensure_ascii=False) if items else None

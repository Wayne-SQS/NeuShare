"""Shared helpers: datetime formatting and resource file-existence check.

The datetime wire format is frozen by the API contract the Vue and HarmonyOS
clients already parse (``yyyy-MM-ddTHH:mm:ss``); changing it breaks both clients.
"""
import re
from datetime import datetime
from typing import Optional

from app.core.config import settings

_CAMEL_RE = re.compile(r"_([a-z])")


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

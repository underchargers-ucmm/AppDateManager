"""Bounded diagnostic log retrieval; no arbitrary paths and no credential stores."""
import hashlib
import json
import os
import pathlib
import re
import stat

import adm_host as host
from adm_store import ROOT, integer

# Native tunnel output can include transport payloads. Only diagnostic fields
# and recognized failure categories are retained for these two sources.
TUNNEL_FIELDS = {"level", "time", "timestamp", "event", "status", "code", "error_kind", "kind"}
SAFE_VALUE = re.compile(r"^[a-zA-Z0-9_.:+ -]{1,100}$")
TUNNEL_TERMS = {
    "dns_resolution_failure": ("no such host", "dns", "not_found", "lookup api.openai.com"),
    "timeout": ("timed out", "timeout", "deadline exceeded"),
    "network_error": ("network_error", "network error", "connection refused", "connection reset"),
    "reconnect": ("reconnect", "retry", "backoff"),
    "connected": ("connected", "initialized", "ready"),
}


def sources():
    tunnel = pathlib.Path.home() / "Library/Logs/ADM"
    return {
        "worker": ROOT / "worker-output.log",
        "self_update": ROOT / "self-maintain/log.txt",
        "tunnel_stdout": tunnel / "tunnel-work.log",
        "tunnel_stderr": tunnel / "tunnel-work-error.log",
        **{f"audit_{i}": ROOT / ("host-audit.jsonl" if not i else f"host-audit.{i}.jsonl") for i in range(5)},
    }


def identity(info):
    return hashlib.sha256(f"{info.st_dev}:{info.st_ino}".encode()).hexdigest()[:24]


def catalog():
    result = []
    for key, path in sources().items():
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise OSError("Not a regular file")
            result.append({"source": key, "available": True, "size": info.st_size, "modified": info.st_mtime,
                           "generation": identity(info), "mode": "diagnostic fields" if key.startswith(("tunnel_", "audit_")) else "redacted text"})
        except OSError:
            result.append({"source": key, "available": False})
    return result


def sanitize(source, raw):
    text = raw.decode(errors="replace")
    if source.startswith("audit_"):
        try:
            row = json.loads(text)
            return json.dumps({k: row[k] for k in ("at", "project", "operation", "hash", "prev") if k in row})
        except (ValueError, TypeError):
            return "[unreadable audit record]"
    if source.startswith("tunnel_"):
        result = {}
        try:
            row = json.loads(text)
            if isinstance(row, dict):
                for key in TUNNEL_FIELDS:
                    val = row.get(key)
                    if type(val) in (int, float, bool):
                        result[key] = val
                    elif isinstance(val, str) and SAFE_VALUE.fullmatch(val) and (
                            key in ("time", "timestamp") and re.fullmatch(r"[0-9TtZz. :+\-]+", val)
                            or val.lower() in ("debug", "info", "warn", "warning", "error", "fatal", "connected",
                                               "disconnected", "ready", "retry", "network_error", "not_found", "timeout")):
                        result[key] = val
        except ValueError:
            pass
        lower = text.lower()
        result["categories"] = [category for category, terms in TUNNEL_TERMS.items() if any(t in lower for t in terms)]
        return json.dumps(result) if result["categories"] or len(result) > 1 else "[tunnel event; payload omitted]"
    # Drop whole lines matching credential-shaped material instead of preserving
    # fragments of JWTs or tokens. Other text uses the existing ADM redactor.
    import adm_ai_bridge
    if adm_ai_bridge.SENSITIVE.search(text) or re.search(r"(?i)authorization\s*[:=]|bearer\s+[A-Za-z0-9_./+-]{12,}", text):
        return "[credential-like log line omitted]"
    return host.redact(text.rstrip("\r\n"))


def page(source, offset=None, generation=None, limit=32768, query=None):
    paths = sources()
    if source not in paths:
        raise ValueError("Choose a source from the ADM log catalog.")
    limit = integer(limit, 1024, 65536, "Log page size")
    if offset is not None and (type(offset) is not int or offset < 0):
        raise ValueError("Use the next_offset from the previous page.")
    if query is not None and (not isinstance(query, str) or not 1 <= len(query) <= 200):
        raise ValueError("Search must be a short literal.")
    try:
        fd = os.open(paths[source], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {"source": source, "available": False, "output": "", "next_offset": 0, "eof": True}
    except OSError:
        raise ValueError("The diagnostic log cannot be opened safely.") from None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("The diagnostic source must be a regular file.")
        current = identity(info)
        size = info.st_size
        if generation is not None and generation != current or offset is not None and offset > size:
            return {"source": source, "available": True, "reset_required": True, "generation": current, "size": size}
        start = max(0, size - limit) if offset is None else offset
        # Never return a fragment of an arbitrarily selected line (could split a secret).
        if start:
            stream.seek(start - 1)
            if stream.read(1) != b"\n":
                if offset is not None:
                    raise ValueError("Use the returned line-aligned cursor.")
                skipped = stream.readline(65537)
                if not skipped.endswith(b"\n"):
                    return {"source": source, "available": True, "generation": current, "size": size,
                            "output": "", "next_offset": size, "eof": True,
                            "blocked": "Tail intersects an incomplete or oversized record."}
                start = stream.tell()
        stream.seek(start)
        output = []
        end = min(size, start + limit)
        while stream.tell() < end:
            pos = stream.tell()
            raw = stream.readline(65537)
            if not raw:
                break
            if len(raw) > 65536:
                # Skip the remainder without returning partial unredacted data.
                # Bounded scan; tell the caller explicitly if an oversized line blocks paging.
                return {"source": source, "available": True, "generation": current, "size": size,
                        "output": "\n".join(output), "next_offset": pos, "eof": False,
                        "blocked": "Oversized log record omitted; choose a later tail or rotate locally."}
            if not raw.endswith(b"\n"):
                # A writer may still be appending. Retry from this line next time.
                stream.seek(pos)
                break
            line = sanitize(source, raw)
            if query is None or query.casefold() in line.casefold():
                output.append(line)
        cursor = stream.tell()
        return {"source": source, "available": True, "generation": current, "size": size,
                "offset": start, "next_offset": cursor, "eof": cursor >= size,
                "waiting_for_complete_line": cursor < size and cursor == start,
                "output": "\n".join(output), "mode": "diagnostic fields" if source.startswith(("tunnel_", "audit_")) else "redacted text"}

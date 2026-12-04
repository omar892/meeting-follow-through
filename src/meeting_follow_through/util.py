"""Small shared helpers: text normalisation, hashing, atomic JSON files, dates."""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import tempfile

try:  # POSIX advisory lock; on other platforms writes are still atomic, just unlocked.
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

WS = re.compile(r"\s+")
STOPWORDS = {
    "a", "an", "the", "to", "of", "for", "and", "or", "on", "in", "at", "by", "with", "from",
    "is", "be", "will", "we", "our", "it", "this", "that", "up", "out", "about", "into", "all",
    "please", "can", "should", "need", "needs", "get", "make", "do", "does", "new",
}


def squash(s: str) -> str:
    """Collapse whitespace and unify quotes/dashes so verbatim checks ignore formatting noise."""
    s = (s or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-").replace(" ", " ")
    return WS.sub(" ", s).strip()


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", squash(s).lower()).strip()


def stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def tokens(s: str) -> set[str]:
    return {stem(w) for w in norm(s).split() if w not in STOPWORDS and len(w) > 1}


def similarity(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def short_hash(*parts: str, n: int = 12) -> str:
    h = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return h[:n]


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def parse_date(s: str | None) -> dt.date | None:
    if not s:
        return None
    return dt.date.fromisoformat(s[:10])


def read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_json(path: str, data) -> None:
    """Atomic write: temp file in the same directory, fsync, then os.replace."""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def file_lock(path: str):
    """Exclusive lock so two runs (cron + chat) never interleave state writes."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a+") as f:
        if fcntl:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)

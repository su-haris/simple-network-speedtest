"""Run counter for nws.sh, served at runs.nws.sh.

GET / increments the counter and returns the new total as plain text.
HEAD / and GET /count return the total without incrementing it.
"""

import fcntl
import logging
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from flask import Flask, request

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent / "data"))
COUNTER_FILE = DATA_DIR / "counter.txt"
LOCK_FILE = DATA_DIR / "counter.lock"

app = Flask(__name__)
logger = logging.getLogger("runs")


class CounterError(Exception):
    """The counter file exists but cannot be trusted."""


@contextmanager
def counter_lock():
    # One exclusive lock shared by every gunicorn worker and thread.
    with open(LOCK_FILE, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def read_counter():
    try:
        raw = COUNTER_FILE.read_text().strip()
    except FileNotFoundError:
        return 0
    if not raw.isdigit():
        # Never fall back to zero here: that would wipe the real total.
        raise CounterError(f"counter file holds non-numeric data: {raw[:20]!r}")
    return int(raw)


def write_counter(value):
    # Write to a temporary file, then rename it into place, so a crash can
    # never leave a half-written counter behind.
    fd, tmp = tempfile.mkstemp(dir=DATA_DIR, prefix=".counter-")
    try:
        with os.fdopen(fd, "w") as file:
            file.write(str(value))
            file.flush()
            os.fsync(file.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, COUNTER_FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def increment_counter():
    with counter_lock():
        value = read_counter() + 1
        write_counter(value)
    return value


def plain(body, status=200):
    return body, status, {"Content-Type": "text/plain; charset=utf-8"}


@app.after_request
def no_cache(response):
    # Cloudflare must never cache the counter, or runs go uncounted.
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def index():
    try:
        if request.method == "HEAD":
            return plain(str(read_counter()))
        return plain(str(increment_counter()))
    except (CounterError, OSError):
        logger.exception("Unable to update the run counter")
        return plain("", 503)


@app.get("/count")
def count():
    try:
        return plain(str(read_counter()))
    except (CounterError, OSError):
        logger.exception("Unable to read the run counter")
        return plain("", 503)


@app.get("/healthz")
def healthz():
    return plain("ok")

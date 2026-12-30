#!/usr/bin/env python3
"""Shared helpers: HTTP (stdlib urllib) and structured output."""
import json
import os
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from http.client import BadStatusLine, IncompleteRead


def http(method, url, headers=None, body=None, form=None, timeout=30):
    """Make an HTTP request and return (status_code, parsed_or_text).

    body: dict -> sent as JSON. form: dict -> sent as x-www-form-urlencoded.
    """
    headers = dict(headers or {})
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif body is not None:
        data = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, _maybe_json(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        return exc.code, _maybe_json(raw)
    except urllib.error.URLError as exc:
        return 0, {"error": f"network error: {exc.reason}"}
    except (OSError, BadStatusLine, IncompleteRead) as exc:
        # The request went out but the reply was lost, so a post may be public.
        return 0, {"error": f"no reply ({exc}) — it may have gone through; check before retrying",
                   "unconfirmed": True}


def _maybe_json(text):
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return text


def emit(ok, **fields):
    """Print a structured JSON result and exit non-zero on failure."""
    payload = {"ok": ok}
    payload.update(fields)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    sys.exit(0 if ok else 1)


# ---- task store (shared by tasks.py, compose.py, post.py) -------------------

def load_tasks(path, must_exist=False):
    """Return the task DB at path; an empty DB if absent (or exit if must_exist)."""
    if not os.path.exists(path):
        if must_exist:
            emit(False, error="no tasks file yet — create a task with tasks.py add")
        return {"tasks": [], "next_id": 1}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        emit(False, error=f"could not read {path}: {exc}")


def save_tasks(path, db):
    """Write the task DB atomically so an interrupted run can't corrupt it."""
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tasks-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(db, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def find_task(db, task_id):
    for t in db["tasks"]:
        if t["id"] == task_id:
            return t
    return None


def expand(task, platforms):
    """The real platforms behind a list: meta is facebook, plus instagram if the task
    has the media it needs. De-duplicated, so no platform is ever listed twice."""
    meta = ["facebook", "instagram"] if task.get("media_url") else ["facebook"]
    return list(dict.fromkeys(q for p in platforms for q in (meta if p == "meta" else [p])))

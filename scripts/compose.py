#!/usr/bin/env python3
"""Attach and preview per-platform captions on a task.

Claude writes the actual copy; this script stores it on the task and enforces
each platform's limits so nothing gets truncated at post time.

Commands:
  set   --task <id> --platform x --caption "..."   (reads --caption or stdin)
  show  --task <id>                                 preview all drafts + checks

Python 3 stdlib only.
"""
import argparse
import sys

import config
from common import emit, expand, find_task, load_tasks, save_tasks

PATH = config.TASKS_PATH

# platform -> (max caption chars or None, link_clickable, note)
LIMITS = {
    "x":         (280,  True,  "≤280 chars incl. link; 1–2 hashtags."),
    "tiktok":    (2200, False, "Link NOT clickable in caption — put it in bio/pinned comment."),
    "instagram": (2200, False, "Link NOT clickable — use 'link in bio'. Up to ~30 hashtags."),
    "meta":      (2200, True,  "Routed to IG (not clickable) + FB (clickable). Keep link in text for FB."),
    "facebook":  (2200, True,  "Link is clickable — include it."),
    "telegram":  (4096, True,  "Link clickable; sent as plain text (no markdown parsing)."),
    "whatsapp":  (4096, True,  "Link clickable in text."),
}


def _load():
    return load_tasks(PATH, must_exist=True)


def _save(db):
    save_tasks(PATH, db)


_find = find_task


def _over(platform, caption):
    limit = LIMITS.get(platform, (None,))[0]
    return bool(caption and limit and len(caption) > limit)


def _caption_for(task, platform):
    """Caption post.py will actually send: facebook/instagram fall back to meta."""
    caps = task["captions"]
    if platform in ("facebook", "instagram"):
        return caps.get(platform) or caps.get("meta")
    return caps.get(platform)


def is_ready(task):
    """Every platform still to be posted has a caption that fits its limit, so cron
    never picks up a post that is unwritten or would be cut off."""
    posted = expand(task, task.get("posted", {}))
    captions = {p: _caption_for(task, p) for p in expand(task, task["platforms"])
                if p not in posted}
    return all(cap and not _over(p, cap) for p, cap in captions.items())


def cmd_set(args):
    caption = args.caption if args.caption is not None else sys.stdin.read()
    caption = caption.strip()
    if not caption:
        emit(False, error="empty caption")
    platform = args.platform.lower()
    if platform not in LIMITS:
        emit(False, error=f"unknown platform '{platform}'", valid=sorted(LIMITS))
    db = _load()
    task = _find(db, args.task)
    if not task:
        emit(False, error=f"no task #{args.task}")
    limit = LIMITS[platform][0]
    over = _over(platform, caption)
    task["captions"][platform] = caption
    complete = is_ready(task)
    if complete and task["status"] == "draft":
        task["status"] = "ready"
    elif not complete and task["status"] == "ready":
        task["status"] = "draft"
    _save(db)
    warnings = []
    if over:
        warnings.append(f"caption is {len(caption)}/{limit} chars — trim it")
    if platform not in task["platforms"] + expand(task, task["platforms"]):
        warnings.append(f"'{platform}' is not a target platform on task #{args.task} "
                        f"({', '.join(task['platforms'])}) — it won't be posted")
    emit(not over,
         task=args.task, platform=platform, length=len(caption), limit=limit,
         over_limit=over, warning="; ".join(warnings) or None,
         status=task["status"])


def cmd_show(args):
    db = _load()
    task = _find(db, args.task)
    if not task:
        emit(False, error=f"no task #{args.task}")
    preview = {}
    for platform in expand(task, task["platforms"]):
        cap = _caption_for(task, platform)
        limit, clickable, note = LIMITS.get(platform, (None, True, ""))
        preview[platform] = {
            "caption": cap,
            "length": len(cap) if cap else 0,
            "limit": limit,
            "over_limit": bool(cap and limit and len(cap) > limit),
            "link_clickable_in_caption": clickable,
            "note": note,
            "missing": cap is None,
        }
    emit(True, product=task["product"], link=task["link"],
         status=task["status"], platforms=preview)


def main():
    p = argparse.ArgumentParser(description="Attach/preview per-platform captions")
    sub = p.add_subparsers(dest="cmd", required=True)

    ps = sub.add_parser("set")
    ps.add_argument("--task", type=int, required=True)
    ps.add_argument("--platform", required=True)
    ps.add_argument("--caption", help="caption text; if omitted, read from stdin")
    ps.set_defaults(func=cmd_set)

    psh = sub.add_parser("show")
    psh.add_argument("--task", type=int, required=True)
    psh.set_defaults(func=cmd_show)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

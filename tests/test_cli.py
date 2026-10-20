#!/usr/bin/env python3
"""End-to-end tests for the CLIs. Stdlib only, no network.

Each test runs the real scripts against a throwaway $SHOPEE_SKILL_HOME, and
only uses dry-run / --check paths, so nothing is ever posted or fetched.

    python3 -m unittest discover -s tests
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")

CREDS = {
    "shopee_affiliate": {"app_id": "1", "secret": "s"},
    "shopee_shop": {"partner_id": "1", "partner_key": "k", "shop_id": "42", "access_token": "t"},
    "meta": {"access_token": "t", "ig_user_id": "9", "fb_page_id": "8"},
    "x": {"access_token": "t"},
    "telegram": {"bot_token": "123:SECRET", "chat_id": "@chan"},
}


class CLITest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.env = dict(os.environ, SHOPEE_SKILL_HOME=self.home)
        path = os.path.join(self.home, "credentials.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(CREDS, fh)
        os.chmod(path, 0o600)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, script, *args, expect=0):
        proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, script), *args],
                              env=self.env, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(proc.returncode, expect,
                         f"{script} {args} exited {proc.returncode}\n{proc.stdout}{proc.stderr}")
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError:
            return proc.stdout

    def add_task(self, platforms="telegram,x", schedule=None):
        args = ["add", "--product", "Earbuds", "--link", "https://s.shopee.co.th/abc",
                "--platforms", platforms]
        if schedule:
            args += ["--schedule", schedule]
        return self.run_cli("tasks.py", *args)["created"]["id"]

    def tasks_db(self):
        with open(os.path.join(self.home, "tasks.json"), encoding="utf-8") as fh:
            return json.load(fh)

    # ---- tasks / compose ------------------------------------------------

    def test_task_becomes_ready_only_when_all_captions_fit(self):
        tid = self.add_task()
        self.run_cli("compose.py", "set", "--task", str(tid), "--platform", "telegram",
                     "--caption", "หูฟังคุ้มมาก 🎧 https://s.shopee.co.th/abc")
        self.assertEqual(self.tasks_db()["tasks"][0]["status"], "draft")
        # over-limit X caption must not promote the task
        out = self.run_cli("compose.py", "set", "--task", str(tid), "--platform", "x",
                           "--caption", "x" * 300, expect=1)
        self.assertTrue(out["over_limit"])
        self.assertEqual(self.tasks_db()["tasks"][0]["status"], "draft")
        self.run_cli("compose.py", "set", "--task", str(tid), "--platform", "x",
                     "--caption", "Best budget earbuds https://s.shopee.co.th/abc")
        self.assertEqual(self.tasks_db()["tasks"][0]["status"], "ready")

    def test_compose_warns_for_platform_not_on_task(self):
        tid = self.add_task(platforms="telegram")
        out = self.run_cli("compose.py", "set", "--task", str(tid), "--platform", "x",
                           "--caption", "hello")
        self.assertIn("not a target platform", out["warning"])

    def test_due_returns_only_ready_tasks(self):
        draft = self.add_task()
        ready = self.add_task(platforms="telegram")
        self.run_cli("compose.py", "set", "--task", str(ready), "--platform", "telegram",
                     "--caption", "ready to go")
        out = self.run_cli("tasks.py", "due")
        self.assertEqual([t["id"] for t in out["tasks"]], [ready])
        out = self.run_cli("tasks.py", "due", "--all")
        self.assertEqual(sorted(t["id"] for t in out["tasks"]), sorted([draft, ready]))

    def test_due_exits_3_when_nothing_due(self):
        out = self.run_cli("tasks.py", "due", expect=3)
        self.assertEqual(out["count"], 0)

    def test_timezone_aware_schedules_do_not_crash(self):
        past = self.add_task(platforms="telegram", schedule="2020-01-01T09:00+07:00")
        self.add_task(platforms="telegram", schedule="2999-01-01T09:00+07:00")
        self.add_task(platforms="telegram", schedule="2999-01-01T09:00")
        out = self.run_cli("tasks.py", "due", "--all")
        self.assertEqual([t["id"] for t in out["tasks"]], [past])
        self.run_cli("tasks.py", "next")
        self.run_cli("tasks.py", "list", "--due")

    def test_bad_schedule_rejected(self):
        self.run_cli("tasks.py", "add", "--product", "p", "--link", "l",
                     "--platforms", "x", "--schedule", "tomorrow", expect=1)

    # ---- post (dry-run only) -------------------------------------------

    def test_dry_run_masks_bot_token_and_writes_nothing(self):
        tid = self.add_task(platforms="telegram")
        before = self.tasks_db()
        out = self.run_cli("post.py", "--task", str(tid), "--platform", "telegram")
        self.assertEqual(out["mode"], "dry-run")
        self.assertNotIn("SECRET", json.dumps(out))
        self.assertEqual(self.tasks_db(), before)

    def test_already_posted_platforms_are_skipped(self):
        tid = self.add_task(platforms="telegram,x")
        db = self.tasks_db()
        db["tasks"][0]["posted"] = {"telegram": {"status": 200}}
        with open(os.path.join(self.home, "tasks.json"), "w", encoding="utf-8") as fh:
            json.dump(db, fh)
        out = self.run_cli("post.py", "--task", str(tid), "--platform", "all")
        self.assertIn("skipped", out["results"]["telegram"])
        self.assertIn("would_POST", out["results"]["x"])
        out = self.run_cli("post.py", "--task", str(tid), "--platform", "telegram", "--force")
        self.assertIn("would_POST", out["results"]["telegram"])

    def test_facebook_uses_its_own_caption_then_meta(self):
        tid = self.add_task(platforms="facebook")
        self.run_cli("compose.py", "set", "--task", str(tid), "--platform", "meta",
                     "--caption", "meta caption")
        out = self.run_cli("post.py", "--task", str(tid), "--platform", "facebook")
        self.assertEqual(out["results"]["facebook"]["message"], "meta caption")
        self.run_cli("compose.py", "set", "--task", str(tid), "--platform", "facebook",
                     "--caption", "fb caption")
        out = self.run_cli("post.py", "--task", str(tid), "--platform", "facebook")
        self.assertEqual(out["results"]["facebook"]["message"], "fb caption")
        self.assertIn("/v23.0/", out["results"]["facebook"]["would_POST"])

    def test_unknown_platform_rejected(self):
        tid = self.add_task(platforms="telegram")
        self.run_cli("post.py", "--task", str(tid), "--platform", "myspace", expect=1)

    # ---- config / shopee clients ---------------------------------------

    def test_config_check_and_permission_warning(self):
        out = self.run_cli("config.py", "--check", "--json")
        self.assertTrue(out["sections"]["telegram"]["configured"])
        self.assertFalse(out["sections"]["tiktok"]["configured"])
        self.assertIsNone(out["warning"])
        if os.name == "posix":
            os.chmod(os.path.join(self.home, "credentials.json"), 0o644)
            out = self.run_cli("config.py", "--check", "--json")
            self.assertIn("chmod 600", out["warning"])

    def test_missing_section_exits_2(self):
        tid = self.add_task(platforms="tiktok")
        self.run_cli("post.py", "--task", str(tid), "--platform", "tiktok", expect=2)

    def test_shopee_check_modes_make_no_network_calls(self):
        out = self.run_cli("shopee_affiliate.py", "link", "--url", "https://shopee.co.th/x",
                           "--sub-id", "c1", "--check")
        self.assertEqual(out["would_send"]["variables"]["input"]["subIds"], ["c1"])
        self.run_cli("shopee_shop.py", "item", "--id", "7", "--check")


if __name__ == "__main__":
    unittest.main()

"""Наблюдатель рассылки "ЖЖ ИИ": контрольная копия сразу, письмо подписчикам в назначенное время без согласования."""
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOON = 1799485200.0  # суббота 09.01.2027, 12:00 по Москве
SEND_AT = "2027-01-09T12:00:00+03:00"

FAKE_GATEWAY = '''#!/usr/bin/env python3
import os, sys
state = os.environ["DIGEST_STATE"]; sys.stdin.buffer.read()
action, number = os.environ["SSH_ORIGINAL_COMMAND"].split()
open(os.path.join(state, "calls.log"), "a").write(action + " " + number + "\\n")
if action == "send": open(os.path.join(state, number + ".sent"), "w").write("x")
print("ok")
'''


def sh(cwd, *args):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"})


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.origin = self.tmp / "origin"; self.origin.mkdir()
        sh(self.origin, "git", "init", "-q", "-b", "main")
        (self.origin / "README.md").write_text("site")
        sh(self.origin, "git", "add", "-A"); sh(self.origin, "git", "commit", "-qm", "init")
        self.gateway = self.tmp / "gateway"; self.gateway.write_text(FAKE_GATEWAY); self.gateway.chmod(0o755)
        os.environ.update(DIGEST_REPO=str(self.tmp / "clone"), DIGEST_STATE=str(self.tmp / "state"),
                          DIGEST_GATEWAY=str(self.gateway), DIGEST_REMOTE=str(self.origin),
                          DIGEST_PULLS=(self.tmp / "pulls-{}.json").as_uri().replace("%7B%7D", "{}"))
        self.pulls([{"state": "open", "merged_at": None}])
        sys.path.insert(0, str(ROOT / "deploy"))
        import digest_watch
        self.watch = importlib.reload(digest_watch)
        (self.tmp / "state").mkdir()

    def put(self, branch, subject, number="7", send_at=SEND_AT):
        sh(self.origin, "git", "checkout", "-q", "-B", branch)
        folder = self.origin / "digest" / "issues" / number; folder.mkdir(parents=True, exist_ok=True)
        (folder / "page.html").write_text("<!doctype html>page " + subject)
        (folder / "mail.json").write_text(json.dumps({"number": int(number), "subject": subject, "html": "h", "text": "t", "send_at": send_at}))
        sh(self.origin, "git", "add", "-A"); sh(self.origin, "git", "commit", "-qm", subject)

    def pulls(self, answer, number="7"):
        """Ответ GitHub о запросах на слияние ветки выпуска. None - GitHub не ответил."""
        target = self.tmp / f"pulls-{number}.json"
        target.unlink(missing_ok=True)
        if answer is not None:
            target.write_text(answer if isinstance(answer, str) else json.dumps(answer))

    def tick(self, now):
        self.watch.fetch(); self.watch.step(now)
        log = self.tmp / "state" / "calls.log"
        return [line.split()[0] for line in log.read_text().splitlines()] if log.exists() else []

    def test_control_copy_at_once_and_letter_at_the_set_time_without_approval(self):
        self.put("digest-issue/7", "Тема")
        self.assertEqual(self.tick(NOON - 5400), ["publish", "test"])
        self.assertEqual(self.tick(NOON - 60), ["publish", "test"])  # до времени отправки ничего не уходит
        self.assertEqual(self.tick(NOON + 60), ["publish", "test", "send"])
        self.assertEqual(self.tick(NOON + 360), ["publish", "test", "send"])  # второй раз не отправляется

    def test_new_version_gives_a_new_control_copy_and_half_an_hour_more(self):
        self.put("digest-issue/7", "Тема")
        self.tick(NOON - 5400)
        self.put("digest-issue/7", "Тема после правки")
        self.assertEqual(self.tick(NOON - 600), ["publish", "test", "publish", "test"])
        self.assertNotIn("send", self.tick(NOON + 60))  # с новой контрольной копии прошло 11 минут
        self.assertEqual(self.tick(NOON - 600 + self.watch.HOLD + 1)[-1], "send")

    def test_issue_merged_into_main_is_sent_too(self):
        self.put("digest-issue/7", "Тема")
        sh(self.origin, "git", "checkout", "-q", "main"); sh(self.origin, "git", "merge", "-q", "--no-ff", "-m", "merge", "digest-issue/7")
        sh(self.origin, "git", "branch", "-q", "-D", "digest-issue/7")
        self.assertEqual(self.tick(NOON - 5400), ["publish", "test"])
        self.assertEqual(self.tick(NOON + 60)[-1], "send")

    def test_deleted_branch_stops_the_issue(self):
        self.put("digest-issue/7", "Тема")
        self.tick(NOON - 5400)
        sh(self.origin, "git", "checkout", "-q", "main"); sh(self.origin, "git", "branch", "-q", "-D", "digest-issue/7")
        self.assertEqual(self.tick(NOON + 60), ["publish", "test"])

    def test_closed_pull_request_stops_the_issue_and_reopened_one_lets_it_go(self):
        self.put("digest-issue/7", "Тема")
        self.tick(NOON - 5400)
        self.pulls([{"state": "closed", "merged_at": None}])
        self.assertEqual(self.tick(NOON + 60), ["publish", "test"])
        self.assertEqual(self.tick(NOON + 360), ["publish", "test"])
        log = (self.tmp / "state" / "watch.log").read_text()
        self.assertEqual(log.count("отправка остановлена - запрос на слияние закрыт без слияния"), 1)
        # Закрытый запрос рядом с открытым не мешает: выпуск идет по открытому.
        self.pulls([{"state": "closed", "merged_at": None}, {"state": "open", "merged_at": None}])
        self.assertEqual(self.tick(NOON + 660)[-1], "send")

    def test_merged_pull_request_and_branch_without_one_are_sent(self):
        self.put("digest-issue/7", "Тема")
        self.tick(NOON - 5400)
        self.pulls([{"state": "closed", "merged_at": "2027-01-09T08:00:00Z"}])
        self.assertEqual(self.tick(NOON + 60)[-1], "send")
        self.put("digest-issue/8", "Ветка без запроса", number="8", send_at="2027-01-10T12:00:00+03:00")
        self.pulls([], number="8")
        self.tick(NOON + 3600)
        self.assertEqual(self.tick(NOON + 24 * 3600 + 60).count("send"), 2)

    def test_unknown_pull_request_state_holds_the_letter(self):
        self.put("digest-issue/7", "Тема")
        self.tick(NOON - 5400)
        for answer in (None, "{не json", json.dumps({"message": "API rate limit exceeded"}), json.dumps([{"merged_at": None}])):
            self.pulls(answer)
            self.assertEqual(self.tick(NOON + 60), ["publish", "test"], answer)
        self.assertIn("отправка отложена", (self.tmp / "state" / "watch.log").read_text())
        self.pulls([{"state": "open", "merged_at": None}])
        self.assertEqual(self.tick(NOON + 360)[-1], "send")

    def test_issue_in_main_does_not_ask_about_pull_requests(self):
        self.put("digest-issue/7", "Тема")
        sh(self.origin, "git", "checkout", "-q", "main"); sh(self.origin, "git", "merge", "-q", "--no-ff", "-m", "merge", "digest-issue/7")
        sh(self.origin, "git", "branch", "-q", "-D", "digest-issue/7")
        self.pulls(None)
        self.tick(NOON - 5400)
        self.assertEqual(self.tick(NOON + 60)[-1], "send")

    def test_old_and_far_future_issues_start_nothing(self):
        self.put("digest-issue/7", "Старый выпуск")
        self.assertEqual(self.tick(NOON + self.watch.FRESH + 60), [])
        self.put("digest-issue/8", "Выпуск с ошибкой в дате", number="8", send_at="2027-03-09T12:00:00+03:00")
        self.assertEqual(self.tick(NOON), ["publish", "test"])  # только выпуск 7: он еще свежий

    def test_failed_gateway_is_not_hammered_every_run(self):
        self.gateway.write_text(FAKE_GATEWAY.replace('print("ok")', 'sys.exit(1) if action == "test" else print("ok")'))
        self.put("digest-issue/7", "Тема")
        self.assertEqual(self.tick(NOON - 5400), ["publish", "test"])
        self.assertEqual(self.tick(NOON - 5100), ["publish", "test"])  # через 5 минут шлюз не трогаем
        self.gateway.write_text(FAKE_GATEWAY)
        self.assertEqual(self.tick(NOON - 5400 + self.watch.RETRY_AFTER + 1), ["publish", "test", "publish", "test"])
        self.assertEqual(self.tick(NOON + 60)[-1], "send")

    def test_broken_issue_does_not_block_another_and_same_answer_is_logged_once(self):
        self.put("digest-issue/6", "Сломанный", number="6")
        (self.origin / "digest" / "issues" / "6" / "mail.json").write_text("{не json")
        sh(self.origin, "git", "add", "-A"); sh(self.origin, "git", "commit", "-qm", "broken")
        sh(self.origin, "git", "checkout", "-q", "main")
        self.put("digest-issue/7", "Тема")
        self.assertEqual(self.tick(NOON - 5400), ["publish", "test"])
        self.tick(NOON - 5100)
        log = (self.tmp / "state" / "watch.log").read_text()
        self.assertEqual(log.count("6: ошибка"), 1)


if __name__ == "__main__":
    unittest.main()

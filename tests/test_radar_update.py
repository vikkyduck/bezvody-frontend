"""Обновление шлюза и наблюдателя на сервере из main: deploy/radar_update.py.

    python3 -m unittest discover -s tests -p 'test_*.py'

Репозиторий сайта подменен локальным, тесты репозитория - функцией, которая отвечает "прошли" или "не прошли".
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("radar_update", ROOT / "deploy" / "radar_update.py")
update = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = update
spec.loader.exec_module(update)


def sh(cwd, *args):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"})


@unittest.skipUnless(shutil.which("git") and shutil.which("tar"), "нужны git и tar")
class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.origin, self.sbin = self.tmp / "origin", self.tmp / "sbin"
        (self.origin / "deploy").mkdir(parents=True)
        (self.origin / "tests").mkdir()
        self.sbin.mkdir()
        sh(self.origin, "git", "init", "-q", "-b", "main")
        self.commit(gateway="gateway 1", watch="watch 1")
        self.paths = update.Paths(
            home=self.tmp / "update", remote=str(self.origin), lock=self.tmp / "lock", off=self.tmp / "no-auto-update",
            targets={"deploy/radar_gateway.py": self.sbin / "nowater-radar", "deploy/radar_watch.py": self.sbin / "nowater-radar-watch"})
        (self.sbin / "nowater-radar").write_text("gateway 1")
        (self.sbin / "nowater-radar-watch").write_text("watch 1")
        self.seen: list[str] = []

    def commit(self, **files: str) -> None:
        names = {"gateway": "deploy/radar_gateway.py", "watch": "deploy/radar_watch.py", "test": "tests/test_x.py"}
        for key, text in files.items():
            (self.origin / names[key]).write_text(text)
        sh(self.origin, "git", "add", "-A")
        sh(self.origin, "git", "commit", "-qm", "правка", "--allow-empty")

    def answer(self, ok: bool):
        def run(folder: Path):
            # Тесты видят тот же код, который будет поставлен.
            self.seen.append((folder / "deploy" / "radar_gateway.py").read_text())
            return ok, "OK" if ok else "FAILED (failures=1)\nAssertionError: что-то сломано"
        return run

    def log(self) -> str:
        path = self.paths.home / "log"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def test_same_code_does_nothing(self):
        self.assertEqual(update.run(self.paths, self.answer(True)), 0)
        self.assertEqual(self.seen, [])
        self.assertEqual(self.log(), "")

    def test_new_gateway_is_installed_after_tests_pass(self):
        self.commit(gateway="gateway 2")
        self.assertEqual(update.run(self.paths, self.answer(True)), 0)
        self.assertEqual(self.seen, ["gateway 2"])
        target = self.sbin / "nowater-radar"
        self.assertEqual(target.read_text(), "gateway 2")
        self.assertTrue(os.access(target, os.X_OK))
        self.assertEqual((self.sbin / "nowater-radar-watch").read_text(), "watch 1")
        self.assertIn("тесты прошли, обновлено: deploy/radar_gateway.py", self.log())
        self.assertIn(update.version(b"gateway 1") + " -> " + update.version(b"gateway 2"), self.log())
        self.assertFalse(self.paths.checkout.exists())
        # Повторный запуск ничего не делает.
        self.assertEqual(update.run(self.paths, self.answer(True)), 0)
        self.assertEqual(len(self.seen), 1)

    def test_watcher_is_updated_too(self):
        self.commit(gateway="gateway 2", watch="watch 2")
        update.run(self.paths, self.answer(True))
        self.assertEqual((self.sbin / "nowater-radar-watch").read_text(), "watch 2")
        self.assertEqual((self.sbin / "nowater-radar").read_text(), "gateway 2")

    def test_failed_tests_keep_old_code_and_wait_for_new_commit(self):
        self.commit(gateway="gateway broken")
        self.assertEqual(update.run(self.paths, self.answer(False)), 1)
        self.assertEqual((self.sbin / "nowater-radar").read_text(), "gateway 1")
        self.assertIn("тесты не прошли, на сервере остался прежний код", self.log())
        self.assertIn("что-то сломано", self.log())
        # Та же main второй раз не проверяется, даже если тесты теперь ответили бы "прошли".
        self.assertEqual(update.run(self.paths, self.answer(True)), 0)
        self.assertEqual(len(self.seen), 1)
        self.assertEqual((self.sbin / "nowater-radar").read_text(), "gateway 1")
        # Новая правка в main проверяется заново и ставится.
        self.commit(gateway="gateway 3")
        self.assertEqual(update.run(self.paths, self.answer(True)), 0)
        self.assertEqual((self.sbin / "nowater-radar").read_text(), "gateway 3")

    def test_other_changes_in_main_do_not_run_tests(self):
        self.commit(test="# новый тест, шлюз прежний")
        self.assertEqual(update.run(self.paths, self.answer(True)), 0)
        self.assertEqual(self.seen, [])

    def test_missing_gateway_is_not_installed_from_scratch(self):
        (self.sbin / "nowater-radar").unlink()
        with self.assertRaisesRegex(RuntimeError, "setup-radar.sh"):
            update.run(self.paths, self.answer(True))
        self.assertFalse((self.sbin / "nowater-radar").exists())

    def test_busy_lock_skips_the_round(self):
        import fcntl
        self.commit(gateway="gateway 2")
        with open(self.paths.lock, "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(update.run(self.paths, self.answer(True)), 0)
        self.assertEqual((self.sbin / "nowater-radar").read_text(), "gateway 1")

    def test_switch_file_turns_update_off(self):
        self.commit(gateway="gateway 2")
        self.paths.off.write_text("")
        self.assertEqual(update.run(self.paths, self.answer(True)), 0)
        self.assertEqual((self.sbin / "nowater-radar").read_text(), "gateway 1")
        self.paths.off.unlink()
        update.run(self.paths, self.answer(True))
        self.assertEqual((self.sbin / "nowater-radar").read_text(), "gateway 2")

    def test_check_reports_without_installing(self):
        self.commit(gateway="gateway 2")
        self.paths.home.mkdir()
        self.assertEqual(update.check(self.paths, self.answer(True)), 0)
        self.assertEqual(update.check(self.paths, self.answer(False)), 1)
        self.assertEqual((self.sbin / "nowater-radar").read_text(), "gateway 1")

    def test_sandbox_has_no_network_no_secrets_and_runs_repo_tests(self):
        calls = []
        original = subprocess.run
        def fake(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, b"OK", b"")
        subprocess.run = fake
        try:
            self.assertEqual(update.sandboxed_tests(Path("/x")), (True, "OK"))
        finally:
            subprocess.run = original
        line = " ".join(calls[0])
        for expected in ("systemd-run", "DynamicUser=yes", "PrivateNetwork=yes", "ProtectSystem=strict",
                         "InaccessiblePaths=-/etc/nowater-radar", "WorkingDirectory=/x",
                         "python3 -m unittest discover -s tests -p test_*.py"):
            self.assertIn(expected, line)


if __name__ == "__main__":
    unittest.main()

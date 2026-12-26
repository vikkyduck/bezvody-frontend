"""Тесты установки шлюза AI-радара: deploy/setup-radar.sh и deploy/setup-radar-watch.sh.

    python3 -m unittest discover -s tests -p 'test_*.py'

Сервер подменен: вместо ssh, scp и git стоят заглушки, настоящий сервер не трогается. Проверяется
часть, которая работает на Mac: что уходит на сервер и что не меняется при обновлении кода.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Заглушка ssh: отвечает на создание временной папки, а запуск серверной части записывает -
# с какими словами ее вызвали и что пришло потоком ввода.
SSH = r"""#!/usr/bin/env bash
while [[ $1 == -* ]]; do shift 2; done
shift  # адрес сервера
echo "$*" >> "$FAKE_STATE/ssh.log"
case "$*" in
  "mktemp -d /var/tmp/nowater-radar-watch."*) echo /var/tmp/nowater-radar-watch.abc12345 ;;
  "mktemp -d /var/tmp/nowater-radar."*) echo /var/tmp/nowater-radar.abc12345 ;;
  "bash /var/tmp/nowater-radar.abc12345/apply.sh "*) cat > "$FAKE_STATE/payload.json"; echo 'версия шлюза: 000000000000' ;;
  "bash /var/tmp/nowater-radar-watch.abc12345/apply-watch.sh "*) echo 'первый запуск: без ошибок' ;;
  *) echo "заглушка ssh не знает команду: $*" >&2; exit 2 ;;
esac
"""

# Заглушка scp складывает отправленные файлы в папку, последний довод - адрес на сервере.
SCP = r"""#!/usr/bin/env bash
files=()
while (( $# > 1 )); do
  case "$1" in
    -q) shift ;;
    -o|-J) shift 2 ;;
    *) files+=("$1"); shift ;;
  esac
done
cp "${files[@]}" "$FAKE_STATE/upload/"
"""

GIT = r"""#!/usr/bin/env bash
case "$1" in
  rev-parse) echo "${FAKE_BRANCH:-main}" ;;
  diff) exit 0 ;;
  *) exit 2 ;;
esac
"""


@unittest.skipUnless(shutil.which("bash"), "нужен bash")
class GatewaySetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin, self.state = self.tmp / "bin", self.tmp / "state"
        for folder in (self.bin, self.state, self.state / "upload"):
            folder.mkdir()
        for name, body in (("ssh", SSH), ("scp", SCP), ("git", GIT)):
            path = self.bin / name
            path.write_text(body, encoding="utf-8")
            path.chmod(path.stat().st_mode | stat.S_IEXEC)

    def run_setup(self, answers: str, *args: str, **env: str) -> subprocess.CompletedProcess:
        full = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_STATE": str(self.state), **env}
        for name in ("BV_JUMP", "BV_SERVER"):
            full.pop(name, None)
        return subprocess.run(["bash", str(ROOT / "deploy" / "setup-radar.sh"), *args], input=answers,
                              capture_output=True, text=True, env=full, timeout=60)

    def test_seven_empty_answers_update_the_code_and_keep_mail_and_recipients(self):
        """Так обновляется только код: printf с семью переводами строки вместо ответов на вопросы."""
        done = self.run_setup("\n" * 7, "--no-eva")
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads((self.state / "payload.json").read_text(encoding="utf-8"))
        self.assertEqual(payload, {"key": "", "mail": None, "recipients": None})
        # На сервер уходит шлюз из репозитория, следом ставится наблюдатель.
        sent = (self.state / "upload" / "radar_gateway.py").read_bytes()
        self.assertEqual(sent, (ROOT / "deploy" / "radar_gateway.py").read_bytes())
        self.assertEqual((self.state / "upload" / "radar_watch.py").read_bytes(), (ROOT / "deploy" / "radar_watch.py").read_bytes())
        self.assertEqual((self.state / "upload" / "radar_update.py").read_bytes(), (ROOT / "deploy" / "radar_update.py").read_bytes())
        self.assertIn("версия шлюза: 000000000000", done.stdout)
        self.assertIn("первый запуск: без ошибок", done.stdout)
        calls = (self.state / "ssh.log").read_text(encoding="utf-8")
        self.assertIn("apply.sh /var/tmp/nowater-radar.abc12345 no-eva", calls)

    def test_server_part_reports_the_version_of_the_installed_gateway(self):
        """По этой строке видно, что на сервере стоит шлюз из свежей main, а не из старой копии репозитория."""
        self.run_setup("\n" * 7, "--no-eva")
        apply = self.state / "upload" / "apply.sh"
        self.assertEqual(subprocess.run(["bash", "-n", str(apply)], capture_output=True).returncode, 0)
        text = apply.read_text(encoding="utf-8")
        line = 'echo "версия шлюза: $(sha256sum /usr/local/sbin/nowater-radar | cut -c1-12)"'
        self.assertIn(line, text)
        self.assertLess(text.index("mv -Tf /usr/local/sbin/nowater-radar.next"), text.index(line))
        # Та же команда на файле из репозитория дает значение, с которым сверяется строка с сервера.
        expected = hashlib.sha256((ROOT / "deploy" / "radar_gateway.py").read_bytes()).hexdigest()[:12]
        shown = subprocess.run(f"sha256sum {ROOT / 'deploy' / 'radar_gateway.py'} | cut -c1-12", shell=True, capture_output=True, text=True)
        self.assertEqual(shown.stdout.strip(), expected)

    def test_watcher_setup_installs_update_from_main(self):
        """Обновление из main идет от root перед наблюдателем, его сбой не останавливает наблюдателя."""
        self.run_setup("\n" * 7, "--no-eva")
        apply = self.state / "upload" / "apply-watch.sh"
        self.assertEqual(subprocess.run(["bash", "-n", str(apply)], capture_output=True).returncode, 0)
        text = apply.read_text(encoding="utf-8")
        self.assertIn("mv -Tf /usr/local/sbin/nowater-radar-update.next /usr/local/sbin/nowater-radar-update", text)
        self.assertIn("install -d -o root -g root -m 755 /var/lib/nowater-radar/update", text)
        self.assertLess(text.index("ExecStartPre=-+/usr/local/sbin/nowater-radar-update"),
                        text.index("ExecStart=/usr/local/sbin/nowater-radar-watch"))
        self.assertIn("/usr/local/sbin/nowater-radar-update --check || true", text)

    def test_answers_change_mail_and_recipients(self):
        answers = "smtp.example.com\n465\nvu@example.com\n\n\nпароль-приложения\na@example.com\nb@example.com\n\n"
        done = self.run_setup(answers, "--no-eva")
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads((self.state / "payload.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["recipients"], ["a@example.com", "b@example.com"])
        self.assertEqual(payload["mail"], {"host": "smtp.example.com", "port": 465, "user": "vu@example.com",
                                           "password": "пароль-приложения", "from": "vu@example.com", "name": "Виктория Уткина"})
        # Пароль и адресаты идут на сервер потоком ввода: в словах команды их нет.
        calls = (self.state / "ssh.log").read_text(encoding="utf-8")
        self.assertNotIn("пароль-приложения", calls)
        self.assertNotIn("a@example.com", calls)

    def test_only_from_main(self):
        done = self.run_setup("\n" * 7, "--no-eva", FAKE_BRANCH="radar-hidden-recipients")
        self.assertEqual(done.returncode, 1)
        self.assertIn("только то, что влито в main", done.stderr)
        self.assertFalse((self.state / "payload.json").exists())


if __name__ == "__main__":
    unittest.main()

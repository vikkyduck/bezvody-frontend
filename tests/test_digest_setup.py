"""Тесты установки рассылки "Дайджест ИИ": deploy/setup-digest.sh.

    python3 -m unittest discover -s tests -p 'test_*.py'

Сервер подменен: вместо ssh, scp и git стоят заглушки, настоящий сервер не трогается.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SSH = r"""#!/usr/bin/env bash
while [[ $1 == -* ]]; do shift 2; done
shift  # адрес сервера
echo "$*" >> "$FAKE_STATE/ssh.log"
case "$*" in
  "mktemp -d /var/tmp/nowater-digest."*) echo /var/tmp/nowater-digest.abc12345 ;;
  "bash /var/tmp/nowater-digest.abc12345/apply-digest.sh "*) echo 'версия шлюза: 000000000000' ;;
  "systemctl disable --now "*|"rm -f "*) echo ok ;;
  *) echo "заглушка ssh не знает команду: $*" >&2; exit 2 ;;
esac
"""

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
class DigestSetupTest(unittest.TestCase):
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

    def run_setup(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        full = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_STATE": str(self.state), **env}
        for name in ("BV_JUMP", "BV_SERVER"):
            full.pop(name, None)
        return subprocess.run(["bash", str(ROOT / "deploy" / "setup-digest.sh"), *args], capture_output=True, text=True, env=full, timeout=60)

    def test_setup_sends_gateway_watcher_and_nginx_from_the_repository(self):
        done = self.run_setup()
        self.assertEqual(done.returncode, 0, done.stderr)
        for name in ("digest_gateway.py", "digest_watch.py", "nginx-nowater-ai-radar.conf"):
            self.assertEqual((self.state / "upload" / name).read_bytes(), (ROOT / "deploy" / name).read_bytes())
        self.assertIn("версия шлюза: 000000000000", done.stdout)
        self.assertIn("apply-digest.sh /var/tmp/nowater-digest.abc12345", (self.state / "ssh.log").read_text(encoding="utf-8"))

    def test_server_part_keeps_subscribers_closed_and_mail_untouched(self):
        self.run_setup()
        apply = self.state / "upload" / "apply-digest.sh"
        self.assertEqual(subprocess.run(["bash", "-n", str(apply)], capture_output=True).returncode, 0)
        text = apply.read_text(encoding="utf-8")
        # Подписчиков пишет сайт, шлюз читает. Остальным папка закрыта.
        self.assertIn("install -d -o bezvody -g radar -m 2750 /var/lib/nowater-digest/site", text)
        self.assertIn("install -d -o bezvody -g radar -m 2770 /var/lib/nowater-digest/site/outbox", text)
        self.assertIn("install -d -o radar -g radar -m 700 /var/lib/nowater-digest/state /var/lib/nowater-digest/repo", text)
        # Почту ставит setup-radar.sh: пароль этот скрипт не спрашивает и файл настроек не пишет.
        self.assertNotIn("password", text)
        self.assertNotIn("> /etc/nowater-radar", text)
        for line in ('echo "версия шлюза: $(sha256sum /usr/local/sbin/nowater-digest | cut -c1-12)"',
                     "systemctl enable --now nowater-digest-watch.timer nowater-digest-outbox.timer",
                     "https://nowater.tech/digest/9999"):
            self.assertIn(line, text)
        # Паузу почты повторная установка не снимает: это делает только --resume.
        self.assertNotIn("state/pause", text)

    def test_terms_are_kept_by_a_timer_of_their_own(self):
        """Сроки хранения названы в политике. Их держит отдельный таймер: остановка рассылки его не выключает."""
        self.run_setup()
        text = (self.state / "upload" / "apply-digest.sh").read_text(encoding="utf-8")
        for line in ("'/usr/local/sbin/nowater-digest tidy' '/var/lib/nowater-digest/state /var/lib/nowater-digest/site/outbox'",
                     "cat > /etc/systemd/system/nowater-digest-tidy.timer <<'UNIT'",
                     "OnCalendar=hourly",
                     # Сроки считаются по часам сервера: службы ждут, пока часы сверены.
                     "After=network-online.target time-sync.target",
                     "systemctl enable --now nowater-digest-tidy.timer",
                     "for name in tidy outbox watch; do"):
            self.assertIn(line, text)
        # Команду tidy знает шлюз, и почтовый сервер ей не нужен.
        gateway = (ROOT / "deploy" / "digest_gateway.py").read_text(encoding="utf-8")
        self.assertIn('if words == ["tidy"]:', gateway)
        self.assertEqual(self.run_setup("--off").returncode, 0)
        self.assertNotIn("tidy", (self.state / "ssh.log").read_text(encoding="utf-8").splitlines()[-1])

    def test_server_part_waits_for_the_shared_deploy_lock(self):
        """Настройку nginx меняют три скрипта, а обновление радара из main берет тот же замок: работают по очереди."""
        self.run_setup()
        text = (self.state / "upload" / "apply-digest.sh").read_text(encoding="utf-8")
        lock = "exec 9>/var/lock/nowater-branding-maintenance.lock"
        self.assertIn(lock, text)
        self.assertIn("flock -w 60 9 ||", text)
        for change in ("install -o root", "mv -Tf", "systemctl reload nginx", "systemctl daemon-reload"):
            self.assertLess(text.index(lock), text.index(change), change)
        # Тот же замок, что у установки радара, выкладки отчетов и обновления радара из main.
        for name in ("setup-radar.sh", "publish-reports.sh", "radar_update.py"):
            self.assertIn("/var/lock/nowater-branding-maintenance.lock", (ROOT / "deploy" / name).read_text(encoding="utf-8"), name)

    def test_only_from_main(self):
        done = self.run_setup(FAKE_BRANCH="digest-subscription")
        self.assertEqual(done.returncode, 1)
        self.assertIn("только то, что влито в main", done.stderr)
        self.assertFalse((self.state / "upload" / "digest_gateway.py").exists())

    def test_off_and_resume(self):
        self.assertEqual(self.run_setup("--off").returncode, 0)
        self.assertEqual(self.run_setup("--resume").returncode, 0)
        off, resume = (self.state / "ssh.log").read_text(encoding="utf-8").splitlines()
        timers = "systemctl disable --now nowater-digest-watch.timer nowater-digest-outbox.timer"
        services = "systemctl stop nowater-digest-watch.service nowater-digest-outbox.service"
        # Отключить таймеры мало: запуск, который уже идет, продолжал бы отправлять письма. Сначала таймеры, потом службы.
        self.assertIn(timers, off)
        self.assertIn(services, off)
        self.assertLess(off.index(timers), off.index(services))
        self.assertIn("&& " + services + " && echo", off)
        # --resume снимает обе паузы шлюза и счет отказов в очереди подтверждений. Имена файлов задает шлюз.
        gateway = (ROOT / "deploy" / "digest_gateway.py").read_text(encoding="utf-8")
        for name, where in (("pause", 'PAUSE = "pause"'), ("outbox-pause", 'CONFIRM_PAUSE = "outbox-pause"'),
                            ("outbox-refused", 'paths.state / "outbox-refused"')):
            self.assertIn(where, gateway, name)
            self.assertIn(f"/var/lib/nowater-digest/state/{name} ", resume, name)
        self.assertIn("/var/lib/nowater-digest/state/*.failed", resume)
        self.assertEqual(self.run_setup("--wrong").returncode, 2)


if __name__ == "__main__":
    unittest.main()

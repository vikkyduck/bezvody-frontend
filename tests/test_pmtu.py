"""Тесты настройки небольших пакетов на сервере: deploy/setup-pmtu.sh и deploy/server-pmtu.sh.

    python3 -m unittest discover -s tests -p 'test_*.py'

Сервер и ядро подменены: вместо sysctl, ssh, git и curl стоят заглушки, настоящий сервер не трогается.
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

# Заглушка sysctl хранит значения в файлах: один файл на настройку.
SYSCTL = r"""#!/usr/bin/env bash
set -Eeuo pipefail
state=$FAKE_STATE
put() { key=${1%%=*}; value=${1#*=}; echo "${value// /}" > "$state/${key// /}"; }
case "$1" in
  -n) cat "$state/$2" ;;
  -q)
    shift
    if [[ $1 == -w ]]; then shift; for pair in "$@"; do put "$pair"; done
    elif [[ $1 == -p ]]; then while IFS= read -r line; do [[ $line =~ ^[a-z] ]] && put "$line"; done < "$2"
    else exit 2; fi ;;
  *) exit 2 ;;
esac
"""

# Заглушка ssh: пропускает ключи, записывает, шел ли запрос через запасной путь, и выполняет команду на месте.
SSH = r"""#!/usr/bin/env bash
jump=no
while [[ $1 == -* ]]; do [[ $1 == -J ]] && jump=yes; shift 2; done
shift  # адрес сервера
echo "$jump $*" >> "$FAKE_STATE/ssh.log"
if [[ $jump == no && ${FAKE_DIRECT:-ok} == fail ]]; then echo "ssh: напрямую время вышло" >&2; exit 255; fi
if [[ $jump == yes && ${FAKE_JUMP:-ok} == fail ]]; then echo "ssh: запасной путь закрыт" >&2; exit 255; fi
exec "$@"
"""

GIT = r"""#!/usr/bin/env bash
case "$1" in
  rev-parse) echo "${FAKE_BRANCH:-main}" ;;
  diff) exit 0 ;;
  *) exit 2 ;;
esac
"""

CURL = r"""#!/usr/bin/env bash
if [[ ${FAKE_SITE:-200} == timeout ]]; then printf 000; exit 28; fi
printf '%s' "${FAKE_SITE:-200}"
"""


@unittest.skipUnless(shutil.which("bash"), "нужен bash")
class SmallPacketsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin, self.state, self.conf = self.tmp / "bin", self.tmp / "state", self.tmp / "sysctl.d"
        for folder in (self.bin, self.state, self.conf):
            folder.mkdir()
        for name, body in (("sysctl", SYSCTL), ("ssh", SSH), ("git", GIT), ("curl", CURL)):
            path = self.bin / name
            path.write_text(body, encoding="utf-8")
            path.chmod(path.stat().st_mode | stat.S_IEXEC)
        # Прежние значения сервера взяты непохожими на новые: видно, что возврат восстанавливает именно их.
        (self.state / "net.ipv4.tcp_mtu_probing").write_text("0\n")
        (self.state / "net.ipv4.tcp_base_mss").write_text("512\n")
        self.file = self.conf / "60-nowater-pmtu.conf"

    def run_script(self, script: str, *args: str, **env: str) -> subprocess.CompletedProcess:
        full = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_STATE": str(self.state),
                "NOWATER_SYSCTL_DIR": str(self.conf), **env}
        full.pop("BV_JUMP", None) if "BV_JUMP" not in env else None
        return subprocess.run(["bash", str(ROOT / "deploy" / script), *args], capture_output=True, text=True, env=full, timeout=60)

    def value(self, key: str) -> str:
        return (self.state / f"net.ipv4.{key}").read_text().strip()

    def test_server_part_turns_on_and_restores_previous_values(self):
        done = self.run_script("server-pmtu.sh", "status")
        self.assertIn("сейчас: tcp_mtu_probing=0 tcp_base_mss=512, файл настройки нет", done.stdout)

        done = self.run_script("server-pmtu.sh", "on")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("включено: tcp_mtu_probing=2 tcp_base_mss=1024, было: tcp_mtu_probing=0 tcp_base_mss=512", done.stdout)
        text = self.file.read_text(encoding="utf-8")
        self.assertIn("net.ipv4.tcp_mtu_probing = 2\nnet.ipv4.tcp_base_mss = 1024\n", text)
        self.assertEqual((self.value("tcp_mtu_probing"), self.value("tcp_base_mss")), ("2", "1024"))

        # Повторный запуск не затирает исходные значения новыми.
        self.run_script("server-pmtu.sh", "on")
        self.assertIn("# было: tcp_mtu_probing=0 tcp_base_mss=512", self.file.read_text(encoding="utf-8"))

        done = self.run_script("server-pmtu.sh", "off")
        self.assertIn("выключено: tcp_mtu_probing=0 tcp_base_mss=512", done.stdout)
        self.assertFalse(self.file.exists())
        self.assertIn("настройка не была включена", self.run_script("server-pmtu.sh", "off").stdout)
        self.assertEqual(self.run_script("server-pmtu.sh", "сломать").returncode, 2)

    def test_file_without_previous_values_is_left_alone(self):
        self.file.write_text("net.ipv4.tcp_mtu_probing = 2\n", encoding="utf-8")
        done = self.run_script("server-pmtu.sh", "off")
        self.assertEqual(done.returncode, 1)
        self.assertIn("ничего не меняю", done.stderr)
        self.assertTrue(self.file.exists())

    def test_setup_goes_directly_and_checks_the_site(self):
        done = self.run_script("setup-pmtu.sh")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("включено: tcp_mtu_probing=2 tcp_base_mss=1024", done.stdout)
        self.assertIn("открывается: код 200", done.stdout)
        self.assertNotIn("yes ", (self.state / "ssh.log").read_text())

    def test_setup_falls_back_to_the_jump_host(self):
        done = self.run_script("setup-pmtu.sh", FAKE_DIRECT="fail")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("напрямую не получилось, пробую через root@206.189.181.64", done.stdout)
        self.assertIn("yes bash -s -- on", (self.state / "ssh.log").read_text())
        self.assertEqual(self.value("tcp_mtu_probing"), "2")
        # Если не отвечает и запасной путь, сервер не тронут, а человеку сказано, что делать.
        (self.state / "net.ipv4.tcp_mtu_probing").write_text("0\n")
        self.file.unlink()
        done = self.run_script("setup-pmtu.sh", FAKE_DIRECT="fail", FAKE_JUMP="fail")
        self.assertEqual(done.returncode, 1)
        self.assertIn("Пришлите этот вывод в чат", done.stderr)
        self.assertIn("напрямую: ssh: напрямую время вышло", done.stderr)
        self.assertIn("запасной путь: ssh: запасной путь закрыт", done.stderr)
        self.assertEqual(self.value("tcp_mtu_probing"), "0")

    def test_setup_only_from_main_but_status_from_anywhere(self):
        done = self.run_script("setup-pmtu.sh", FAKE_BRANCH="server-small-packets")
        self.assertEqual(done.returncode, 1)
        self.assertIn("только то, что влито в main", done.stderr)
        self.assertEqual(self.value("tcp_mtu_probing"), "0")
        done = self.run_script("setup-pmtu.sh", "--status", FAKE_BRANCH="server-small-packets")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("сейчас: tcp_mtu_probing=0 tcp_base_mss=512", done.stdout)
        self.assertEqual(self.run_script("setup-pmtu.sh", "--сломать").returncode, 2)

    def test_setup_says_when_the_site_still_does_not_open(self):
        done = self.run_script("setup-pmtu.sh", FAKE_SITE="timeout")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("пока не открывается (код 000)", done.stdout)
        done = self.run_script("setup-pmtu.sh", "--off")
        self.assertIn("выключено: tcp_mtu_probing=0 tcp_base_mss=512", done.stdout)


if __name__ == "__main__":
    unittest.main()

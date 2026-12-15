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

# Заглушка curl отвечает кодом и временем, как настоящий curl с ключом -w '%{http_code} %{time_total}'.
# FAKE_TIMES - время по порядку вызовов: первый вызов скрипта идет до настройки, второй после.
CURL = r"""#!/usr/bin/env bash
n=$(cat "$FAKE_STATE/curl.n" 2>/dev/null || echo 0)
echo $((n + 1)) > "$FAKE_STATE/curl.n"
if [[ ${FAKE_SITE:-200} == timeout ]]; then printf '000 25.000187'; exit 28; fi
times=(${FAKE_TIMES:-0.412345 0.398765})
printf '%s %s' "${FAKE_SITE:-200}" "${times[$n]:-${times[0]}}"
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
        (self.state / "net.ipv4.tcp_base_mss").write_text("1460\n")
        (self.state / "net.ipv4.tcp_retries1").write_text("5\n")
        self.file = self.conf / "60-nowater-pmtu.conf"

    def run_script(self, script: str, *args: str, **env: str) -> subprocess.CompletedProcess:
        full = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_STATE": str(self.state),
                "NOWATER_SYSCTL_DIR": str(self.conf), **env}
        full.pop("BV_JUMP", None) if "BV_JUMP" not in env else None
        return subprocess.run(["bash", str(ROOT / "deploy" / script), *args], capture_output=True, text=True, env=full, timeout=60)

    def value(self, key: str) -> str:
        return (self.state / f"net.ipv4.{key}").read_text().strip()

    def values(self) -> tuple[str, str, str]:
        return self.value("tcp_mtu_probing"), self.value("tcp_base_mss"), self.value("tcp_retries1")

    def test_server_part_turns_on_and_restores_previous_values(self):
        done = self.run_script("server-pmtu.sh", "status")
        self.assertIn("сейчас: tcp_mtu_probing=0 tcp_base_mss=1460 tcp_retries1=5, файл настройки нет", done.stdout)

        done = self.run_script("server-pmtu.sh", "on")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("включено: tcp_mtu_probing=1 tcp_base_mss=512 tcp_retries1=0, "
                      "было: tcp_mtu_probing=0 tcp_base_mss=1460 tcp_retries1=5", done.stdout)
        text = self.file.read_text(encoding="utf-8")
        self.assertIn("net.ipv4.tcp_mtu_probing = 1\nnet.ipv4.tcp_base_mss = 512\nnet.ipv4.tcp_retries1 = 0\n", text)
        self.assertEqual(self.values(), ("1", "512", "0"))

        # Повторный запуск не затирает исходные значения новыми.
        done = self.run_script("server-pmtu.sh", "on")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("# было: tcp_mtu_probing=0 tcp_base_mss=1460 tcp_retries1=5\n", self.file.read_text(encoding="utf-8"))

        done = self.run_script("server-pmtu.sh", "off")
        self.assertIn("выключено: tcp_mtu_probing=0 tcp_base_mss=1460 tcp_retries1=5", done.stdout)
        self.assertEqual(self.values(), ("0", "1460", "5"))
        self.assertFalse(self.file.exists())
        self.assertIn("настройка не была включена", self.run_script("server-pmtu.sh", "off").stdout)
        self.assertEqual(self.run_script("server-pmtu.sh", "сломать").returncode, 2)

    def first_version_is_on(self):
        """Сервер после первой версии скрипта (15.12.2026): две настройки включены, третью она не трогала."""
        self.file.write_text("# было: tcp_mtu_probing=0 tcp_base_mss=1460\n"
                             "net.ipv4.tcp_mtu_probing = 2\nnet.ipv4.tcp_base_mss = 1024\n", encoding="utf-8")
        (self.state / "net.ipv4.tcp_mtu_probing").write_text("2\n")
        (self.state / "net.ipv4.tcp_base_mss").write_text("1024\n")

    def test_upgrade_from_the_first_version_keeps_the_original_values(self):
        self.first_version_is_on()
        done = self.run_script("server-pmtu.sh", "on")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("включено: tcp_mtu_probing=1 tcp_base_mss=512 tcp_retries1=0, "
                      "было: tcp_mtu_probing=0 tcp_base_mss=1460 tcp_retries1=5", done.stdout)
        self.assertEqual(self.values(), ("1", "512", "0"))
        # Еще один запуск: исходным остается значение до первой настройки, а не наш ноль.
        self.run_script("server-pmtu.sh", "on")
        self.assertIn("# было: tcp_mtu_probing=0 tcp_base_mss=1460 tcp_retries1=5\n", self.file.read_text(encoding="utf-8"))
        self.run_script("server-pmtu.sh", "off")
        self.assertEqual(self.values(), ("0", "1460", "5"))

    def test_turning_off_the_first_version_leaves_the_third_setting_alone(self):
        self.first_version_is_on()
        done = self.run_script("server-pmtu.sh", "off")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.values(), ("0", "1460", "5"))
        self.assertFalse(self.file.exists())

    def test_damaged_previous_values_stop_the_script(self):
        self.file.write_text("# было: tcp_mtu_probing=0 tcp_base_mss=много\nnet.ipv4.tcp_mtu_probing = 2\n", encoding="utf-8")
        for mode in ("on", "off"):
            done = self.run_script("server-pmtu.sh", mode)
            self.assertEqual(done.returncode, 1, mode)
        self.assertEqual(self.values(), ("0", "1460", "5"))
        self.assertIn("tcp_base_mss=много", self.file.read_text(encoding="utf-8"))

    def test_file_without_previous_values_is_left_alone(self):
        self.file.write_text("net.ipv4.tcp_mtu_probing = 2\n", encoding="utf-8")
        done = self.run_script("server-pmtu.sh", "off")
        self.assertEqual(done.returncode, 1)
        self.assertIn("ничего не меняю", done.stderr)
        self.assertTrue(self.file.exists())

    def test_setup_goes_directly_and_checks_the_site(self):
        done = self.run_script("setup-pmtu.sh")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("включено: tcp_mtu_probing=1 tcp_base_mss=512 tcp_retries1=0", done.stdout)
        self.assertNotIn("yes ", (self.state / "ssh.log").read_text())
        # Замер с этого компьютера: один раз до настройки, один раз после, и оба раза видно время.
        self.assertIn("[2/4] Замеряю, как сайт открывается с этого компьютера сейчас\n    до настройки: открывается за 0.4 с", done.stdout)
        self.assertIn("[4/4] Проверяю, открывается ли сайт с этого компьютера\n    после настройки: открывается за 0.4 с", done.stdout)
        self.assertNotIn("Пришлите этот вывод", done.stdout)
        self.assertEqual((self.state / "curl.n").read_text().strip(), "2")

    def test_setup_shows_how_much_faster_the_site_opens(self):
        done = self.run_script("setup-pmtu.sh", FAKE_TIMES="3.914227 0.742518")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("до настройки: открывается за 3.9 с", done.stdout)
        self.assertIn("после настройки: открывается за 0.7 с", done.stdout)
        self.assertLess(done.stdout.index("до настройки"), done.stdout.index("включено:"))
        self.assertLess(done.stdout.index("включено:"), done.stdout.index("после настройки"))

    def test_setup_falls_back_to_the_jump_host(self):
        done = self.run_script("setup-pmtu.sh", FAKE_DIRECT="fail")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("напрямую не получилось, пробую через root@206.189.181.64", done.stdout)
        self.assertIn("yes bash -s -- on", (self.state / "ssh.log").read_text())
        self.assertEqual(self.value("tcp_mtu_probing"), "1")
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
        self.assertIn("сейчас: tcp_mtu_probing=0 tcp_base_mss=1460 tcp_retries1=5", done.stdout)
        # Просмотр ничего не меняет и замеряет сайт один раз.
        self.assertIn("[2/2] Проверяю, открывается ли сайт с этого компьютера\n    сейчас: открывается за 0.4 с", done.stdout)
        self.assertNotIn("до настройки", done.stdout)
        self.assertEqual(self.values(), ("0", "1460", "5"))
        self.assertEqual(self.run_script("setup-pmtu.sh", "--сломать").returncode, 2)

    def test_setup_says_when_the_site_still_does_not_open(self):
        done = self.run_script("setup-pmtu.sh", FAKE_SITE="timeout")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("до настройки: не открывается (код 000)", done.stdout)
        self.assertIn("после настройки: не открывается (код 000)\n    Пришлите этот вывод в чат.", done.stdout)
        self.assertEqual(self.values(), ("1", "512", "0"))
        done = self.run_script("setup-pmtu.sh", "--off")
        self.assertIn("выключено: tcp_mtu_probing=0 tcp_base_mss=1460 tcp_retries1=5", done.stdout)

    def test_setup_treats_a_site_error_as_not_opening(self):
        done = self.run_script("setup-pmtu.sh", "--status", FAKE_SITE="502")
        self.assertIn("сейчас: не открывается (код 502)\n    Пришлите этот вывод в чат.", done.stdout)


if __name__ == "__main__":
    unittest.main()

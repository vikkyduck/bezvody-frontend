"""Тесты своего ящика "Дайджеста ИИ": deploy/digest_mail.py.

    python3 -m unittest discover -s tests -p 'test_*.py'

Сервер подменен: проверка почты и запись идут во временную папку, настоящая почта не трогается.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


setup = load("digest_mail", ROOT / "deploy" / "digest_mail.py")
gateway = load("digest_gateway_for_mail", ROOT / "deploy" / "digest_gateway.py")

ASKED = {"host": "SMTP.Service.Example", "port": 587, "user": "api-user", "password": "secret-pass", "from": "Digest@News.Example.com",
         "name": "Виктория Уткина", "reply_to": "VU@example.com", "copy": "owner@example.com"}
WRITTEN = {"host": "smtp.service.example", "port": 587, "user": "api-user", "password": "secret-pass", "from": "digest@news.example.com",
           "name": "Виктория Уткина", "reply_to": "vu@example.com", "copy": "owner@example.com"}


class DigestMailTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "etc").mkdir()
        self.target = self.tmp / "etc" / "digest-mail.json"
        self.checked: list[dict] = []
        self.refusal = ""

    def verify(self, mail: dict) -> None:
        self.checked.append(mail)
        if self.refusal:
            raise setup.Refused(self.refusal)

    def run_main(self, data: object, *argv: str, **change) -> tuple[int, str, str]:
        raw = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = setup.main(["digest_mail.py", *argv], **{"read": lambda limit: raw[:limit], "target": self.target,
                                                            "verify": self.verify, "group": lambda: None, **change})
        return code, out.getvalue(), err.getvalue()

    def test_settings_are_checked_by_the_gateway_and_then_written(self):
        code, out, err = self.run_main(ASKED)
        self.assertEqual((code, err), (0, ""))
        # Сначала проверка, потом запись: шлюз пробовал те же настройки, которые легли в файл.
        self.assertEqual(self.checked, [WRITTEN])
        self.assertEqual(json.loads(self.target.read_text(encoding="utf-8")), WRITTEN)
        # Файл читает только владелец и группа шлюза. Временных копий рядом нет.
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o640)
        self.assertEqual([path.name for path in self.target.parent.iterdir()], ["digest-mail.json"])
        # В ответе названы адреса, пароля в нем нет.
        for word in ("digest@news.example.com через smtp.service.example:587", "Ответы подписчиков идут на vu@example.com",
                     "контрольная копия и итог отправки - на owner@example.com", "deploy/setup-digest.sh --resume"):
            self.assertIn(word, out)
        self.assertNotIn("secret-pass", out)
        # Шлюз принимает этот файл как настройки почты.
        self.assertEqual(gateway.checked(json.loads(self.target.read_text(encoding="utf-8")), "проверка"), WRITTEN)
        self.assertEqual(self.target.name, gateway.OWN_MAIL)
        self.assertEqual(setup.TARGET, gateway.Paths().config / gateway.OWN_MAIL)

    def test_refused_mailbox_leaves_the_previous_settings(self):
        self.target.write_text("прежние настройки", encoding="utf-8")
        self.refusal = "почтовый сервер не принял логин или пароль приложения: 535 5.7.8"
        code, out, err = self.run_main(ASKED)
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, f"Настройки почты дайджеста не менялись: {self.refusal}\n")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "прежние настройки")
        self.assertEqual([path.name for path in self.target.parent.iterdir()], ["digest-mail.json"])

    def test_personal_mailbox_of_the_author_is_written_when_it_is_named(self):
        """Личный ящик автора называет приветственное письмо. Он лежит только в настройках на сервере."""
        code, out, _ = self.run_main({**ASKED, "contact": " Author@Example.com "})
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(self.target.read_text(encoding="utf-8")), {**WRITTEN, "contact": "author@example.com"})
        self.assertIn("Приветственное письмо называет личный ящик автора: author@example.com.", out)
        # Шлюз принимает такие настройки: проверка у него та же.
        self.assertEqual(gateway.checked(json.loads(self.target.read_text(encoding="utf-8")), "")["contact"], "author@example.com")
        # Ящик, который совпал с адресом отправителя, тоже записывается: без этой строки абзаца в письме нет.
        code, _, _ = self.run_main({**ASKED, "contact": "digest@news.example.com"})
        self.assertEqual(json.loads(self.target.read_text(encoding="utf-8"))["contact"], "digest@news.example.com")
        # Не назван - в файле его нет, и скрипт говорит об этом.
        code, out, _ = self.run_main({**ASKED, "contact": ""})
        self.assertEqual((code, json.loads(self.target.read_text(encoding="utf-8"))), (0, WRITTEN))
        self.assertIn("Личный ящик автора не назван: абзаца о нем в приветственном письме не будет.", out)

    def test_only_known_fields_get_into_the_file(self):
        code, _, _ = self.run_main({**ASKED, "reply_to": " Digest@news.example.com ", "copy": "", "port": 465, "extra": "лишнее", "name": "  "})
        self.assertEqual(code, 0)
        # Адрес для ответов и адрес копии записываются, только если отличаются от адреса отправителя.
        self.assertEqual(json.loads(self.target.read_text(encoding="utf-8")),
                         {"host": "smtp.service.example", "port": 465, "user": "api-user", "password": "secret-pass",
                          "from": "digest@news.example.com", "name": ""})

    def test_bad_settings_are_refused_before_any_check(self):
        cases = (("{", "не прочитались"), ("[]", "не прочитались"), ({**ASKED, "host": "smtp example"}, "сервер почты"),
                 ({**ASKED, "host": ""}, "сервер почты"), ({**ASKED, "port": "587"}, "порт"), ({**ASKED, "port": 0}, "порт"),
                 ({**ASKED, "port": True}, "порт"), ({**ASKED, "user": ""}, "имя пользователя и пароль"),
                 ({**ASKED, "password": ""}, "имя пользователя и пароль"), ({**ASKED, "password": "a\nb"}, "имя пользователя и пароль"),
                 ({**ASKED, "password": 5}, "имя пользователя и пароль"), ({**ASKED, "from": "digest"}, "адрес отправителя"),
                 ({**ASKED, "from": "a" * 65 + "@example.com"}, "адрес отправителя"), ({**ASKED, "name": "Имя\r\nBcc: x@example.com"}, "имя отправителя"),
                 ({**ASKED, "reply_to": "кому-то"}, "адрес для ответов"), ({**ASKED, "copy": "owner@"}, "адрес контрольной копии"),
                 ({**ASKED, "contact": "мой ящик"}, "личный ящик автора"),
                 (" " * (setup.MAX_INPUT + 1), "больше 16 КБ"))
        for data, why in cases:
            code, out, err = self.run_main(data)
            self.assertEqual((code, out), (1, ""), why)
            self.assertIn(why, err)
            self.assertTrue(err.startswith("Настройки почты дайджеста не менялись: "), err)
        self.assertEqual((self.checked, self.target.exists()), ([], False))

    def test_without_the_folder_of_the_radar_nothing_is_written(self):
        code, _, err = self.run_main(ASKED, target=self.tmp / "нет" / "digest-mail.json")
        self.assertEqual(code, 1)
        self.assertIn("Сначала deploy/setup-radar.sh", err)
        self.assertEqual(self.checked, [])

        def no_group() -> int:
            raise setup.Refused("на сервере нет пользователя radar. Сначала deploy/setup-radar.sh")
        code, _, err = self.run_main(ASKED, group=no_group)
        self.assertEqual((code, self.checked, self.target.exists()), (1, [], False))

    def test_only_its_own_folder_is_removed_after_the_run(self):
        """Скрипт убирает за собой папку выкладки. Любую другую папку он не трогает."""
        other = self.tmp / "nowater-digest.abc12345"
        other.mkdir()
        self.assertEqual(self.run_main(ASKED, str(other))[0], 0)
        self.assertTrue(other.is_dir())
        for path in ("/var/tmp/nowater-digest.abc12345", "/var/tmp/nowater-digest.Ab1"):
            self.assertTrue(setup.STAGE.fullmatch(path), path)
        for path in ("/var/tmp/nowater-digest.abc/..", "/var/tmp/nowater-digest.", "/var/tmp/nowater-radar.abc12345", "/etc", ""):
            self.assertFalse(setup.STAGE.fullmatch(path), path)

    def test_check_asks_the_gateway_as_the_user_radar_and_keeps_the_password_out_of_the_command(self):
        calls: list[tuple[list[str], dict]] = []
        answer = subprocess.CompletedProcess([], 0, b"", b"")

        def run(command: list[str], **options):
            calls.append((command, options))
            return answer

        with mock.patch.object(setup.subprocess, "run", run), mock.patch.object(setup.shutil, "which", lambda name: "/usr/sbin/runuser"):
            setup.check(WRITTEN)
            (command, options), = calls
            self.assertEqual(command, ["/usr/sbin/runuser", "-u", "radar", "--", "/usr/local/sbin/nowater-digest", "mailcheck"])
            # Настройки с паролем идут потоком ввода. Команду шлюз берет из слов запуска.
            self.assertEqual(json.loads(options["input"].decode("utf-8")), WRITTEN)
            self.assertNotIn("SSH_ORIGINAL_COMMAND", options["env"])
            self.assertNotIn("secret-pass", " ".join(command) + json.dumps(options["env"]))

            # Отказ шлюза передается человеку его же словами, без слова "ошибка".
            answer = subprocess.CompletedProcess([], 1, b"", "ошибка: почтовый сервер не принял логин или пароль приложения: 535 5.7.8\n".encode())
            with self.assertRaisesRegex(setup.Refused, r"^почтовый сервер не принял логин или пароль приложения: 535 5\.7\.8$"):
                setup.check(WRITTEN)
            # На сервере шлюз без команды mailcheck: сначала его обновляют.
            said = "ошибка: команды: publish | test | send | status НОМЕР, например publish 7, а также outbox и tidy\n"
            answer = subprocess.CompletedProcess([], 1, b"", said.encode())
            with self.assertRaisesRegex(setup.Refused, r"прежний шлюз.*deploy/setup-digest\.sh$"):
                setup.check(WRITTEN)
            answer = subprocess.CompletedProcess([], 1, b"", b"")
            with self.assertRaisesRegex(setup.Refused, "шлюз не ответил"):
                setup.check(WRITTEN)

        def broken(command: list[str], **options):
            raise subprocess.TimeoutExpired(command, 180)
        with mock.patch.object(setup.subprocess, "run", broken):
            with self.assertRaisesRegex(setup.Refused, "проверка почты не запустилась: TimeoutExpired"):
                setup.check(WRITTEN)

    def test_gateway_knows_the_command_the_check_runs(self):
        text = (ROOT / "deploy" / "digest_gateway.py").read_text(encoding="utf-8")
        self.assertIn('if words == ["mailcheck"]:', text)
        self.assertEqual(setup.EMAIL.pattern, gateway.EMAIL.pattern)
        self.assertEqual(setup.MAX_INPUT, gateway.MAX_SETTINGS)

    def test_own_words_of_the_script_follow_the_text_rules(self):
        text = (ROOT / "deploy" / "digest_mail.py").read_text(encoding="utf-8")
        for bad in ("ё", "Ё", "—", "–", "«", "»", "помощ", "помога", "способств"):
            self.assertNotIn(bad, text, bad)


if __name__ == "__main__":
    unittest.main()

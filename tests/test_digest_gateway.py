"""Тесты шлюза "Дайджеста ИИ": deploy/digest_gateway.py.

    python3 -m unittest discover -s tests -p 'test_*.py'

Почтовый сервер подменен: письма складываются в список, настоящая почта не трогается.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gateway = load("digest_gateway", ROOT / "deploy" / "digest_gateway.py")
URL = "https://nowater.tech/digest/7"
UNSUBSCRIBE = "https://nowater.tech/digest/otpiska"
SEND_AT = "2027-01-09T12:00:00+03:00"
NOON = 1799485200.0  # 09.01.2027 12:00 по Москве
PAGE = b"<!doctype html><html><head><!-- NOWATER:BRAND:BEGIN --></head><body>page</body></html>"
KEYS = {"anna@example.com": "A" * 24, "boris@example.com": "B" * 24, "vera@example.com": "V" * 24}


def letter(**change) -> bytes:
    data = {"number": 7, "url": URL, "subject": "Тема выпуска", "send_at": SEND_AT,
            "html": f'<a href="{URL}">Весь выпуск</a> <a href="{UNSUBSCRIBE}">Отписаться</a>',
            "text": f"Весь выпуск\n{URL}\n\nОтписаться\n{UNSUBSCRIBE}\n"}
    return json.dumps({**data, **change}, ensure_ascii=False).encode()


class Mail:
    """Подмена почтового сервера. plan: адрес -> исключение, которое он получит вместо доставки."""

    def __init__(self):
        self.sent: list[tuple[str, object]] = []
        self.plan: dict[str, Exception] = {}
        self.opened = 0
        self.down: Exception | None = None

    def __call__(self, settings: dict):
        if self.down:
            raise self.down
        self.opened += 1
        return self

    def send(self, message, to: str) -> None:
        if to in self.plan:
            raise self.plan[to]
        self.sent.append((to, message))

    def close(self) -> None:
        pass

    def to(self) -> list[str]:
        return [address for address, _ in self.sent]


class GatewayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.paths = gateway.Paths(config=self.tmp / "etc", state=self.tmp / "state", pages=self.tmp / "www", site=self.tmp / "site")
        for folder in (self.paths.config, self.paths.state, self.paths.pages, self.paths.site / "outbox"):
            folder.mkdir(parents=True)
        (self.paths.config / "mail.json").write_text(json.dumps(
            {"host": "smtp.example.com", "port": 465, "user": "vu@example.com", "password": "x", "from": "vu@example.com", "name": "Виктория Уткина"}))
        self.people(anna="confirmed", boris="confirmed", vera="pending")
        self.mail = Mail()
        self.clock = NOON - 3600  # суббота, 11:00 по Москве
        self.addCleanup(setattr, gateway, "BETWEEN", gateway.BETWEEN)
        gateway.BETWEEN = 0

    def people(self, **status: str) -> None:
        items = [{"email": f"{name}@example.com", "status": state, "key": KEYS[f"{name}@example.com"], "confirmedAt": f"2027-01-0{n}T10:00:00Z"}
                 for n, (name, state) in enumerate(status.items(), 1)]
        (self.paths.site / "subscribers.json").write_text(json.dumps({"version": 1, "items": items}))

    def run_gateway(self, command: str, data: bytes = b"") -> str:
        return gateway.run(command, io.BytesIO(data), self.paths, mailer=self.mail, now=lambda: self.clock)

    def queue(self, name: str, content: str) -> None:
        """Файл в очереди подтверждений, как его кладет сайт: время файла - время заявки."""
        path = self.paths.site / "outbox" / name
        path.write_text(content)
        os.utime(path, (self.clock, self.clock))

    def prepare(self, data: bytes | None = None) -> None:
        self.run_gateway("publish 7", PAGE)
        self.run_gateway("test 7", data or letter())

    def test_full_cycle_control_copy_then_each_subscriber_once(self):
        self.assertEqual(self.run_gateway("publish 7", PAGE), f"опубликовано: {URL}")
        self.assertEqual(self.paths.page("7").read_bytes(), PAGE)
        answer = self.run_gateway("test 7", letter())
        self.assertIn("контрольная копия отправлена на vu@example.com", answer)
        self.assertIn("не раньше 09.01.2027 12:00", answer)
        self.assertEqual(self.mail.to(), ["vu@example.com"])
        # До назначенного времени подписчикам ничего не уходит.
        with self.assertRaisesRegex(gateway.GatewayError, "рано: отправка назначена на 09.01.2027 12:00"):
            self.run_gateway("send 7", letter())
        self.clock = NOON + 60
        answer = self.run_gateway("send 7", letter())
        self.assertEqual(answer, "письмо выпуска 7 отправлено подписчикам: 2, каждому скрытой копией")
        # Подтвержденные подписчики, потом короткий итог отправителю. Неподтвержденный адрес письма не получает.
        self.assertEqual(self.mail.to(), ["vu@example.com", "anna@example.com", "boris@example.com", "vu@example.com"])
        self.assertNotIn("@", answer)
        with self.assertRaisesRegex(gateway.GatewayError, "уже отправлено"):
            self.run_gateway("send 7", letter())
        with self.assertRaisesRegex(gateway.GatewayError, "страницу после отправки не меняем"):
            self.run_gateway("publish 7", PAGE)
        # Адресов после отправки шлюз не хранит: в отметке только числа.
        self.assertFalse(self.paths.mark("7", "ledger").exists())
        self.assertEqual(json.loads(self.paths.mark("7", "sent").read_text())["sent"], 2)
        self.assertIn("отправлено 2", self.run_gateway("status 7"))

    def test_each_letter_is_a_hidden_copy_with_a_personal_unsubscribe_link(self):
        self.prepare()
        self.clock = NOON + 60
        self.run_gateway("send 7", letter())
        control, anna, boris, report = (message for _, message in self.mail.sent)
        for person, message in (("anna@example.com", anna), ("boris@example.com", boris)):
            link = f"{UNSUBSCRIBE}?k={KEYS[person]}"
            # В поле "Кому" отправитель: адреса подписчика в письме нет.
            self.assertEqual(message["To"], "vu@example.com")
            self.assertNotIn(person, message.as_string())
            self.assertEqual(message["List-Unsubscribe"], f"<{link}>")
            self.assertEqual(message["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
            for part in (message.get_body(("plain",)).get_content(), message.get_body(("html",)).get_content()):
                self.assertIn(link, part)
                self.assertIn(URL, part)
        self.assertNotIn(KEYS["boris@example.com"], anna.as_string())
        # Контрольная копия - то же письмо с общей ссылкой отписки.
        self.assertIn(f'href="{UNSUBSCRIBE}"', control.get_body(("html",)).get_content())
        self.assertIsNone(control["List-Unsubscribe"])
        self.assertIn("отправлено подписчикам: 2", report.get_content())

    def test_send_needs_the_same_letter_and_half_an_hour_after_control_copy(self):
        self.clock = NOON + 600  # выпуск собрали с опозданием
        self.prepare()
        with self.assertRaisesRegex(gateway.GatewayError, "должно пройти 30 минут"):
            self.run_gateway("send 7", letter())
        self.clock += gateway.HOLD + 1
        with self.assertRaisesRegex(gateway.GatewayError, "еще не уходило контрольной копией"):
            self.run_gateway("send 7", letter(subject="Другая тема"))
        self.assertIn("отправлено подписчикам: 2", self.run_gateway("send 7", letter()))

    def test_letter_must_link_to_its_page_and_to_unsubscribe(self):
        self.run_gateway("publish 7", PAGE)
        for broken, why in ((letter(number=8), "не для выпуска 7"), (letter(text="Без ссылок"), "не для выпуска 7"),
                            (letter(html=f'<a href="{URL}">x</a>'), "ссылка отписки"), (letter(send_at="2027-01-09 12:00"), "send_at"),
                            (letter(html=f'<a href="{URL}">x</a> {UNSUBSCRIBE}?k=чужой'), "ссылка отписки"), (b"{", "mail.json")):
            with self.assertRaisesRegex(gateway.GatewayError, why):
                self.run_gateway("test 7", broken)
        self.assertEqual(self.mail.sent, [])

    def test_daily_limit_splits_the_issue_between_days(self):
        self.people(anna="confirmed", boris="confirmed", vera="confirmed")
        self.addCleanup(setattr, gateway, "ISSUE_PER_DAY", gateway.ISSUE_PER_DAY)
        gateway.ISSUE_PER_DAY = 2
        self.prepare()
        self.clock = NOON + 60
        answer = self.run_gateway("send 7", letter())
        self.assertIn("отправлено сейчас: 2, всего: 2 из 3", answer)
        self.assertIn("остальным (1) письмо уйдет завтра", answer)
        self.assertIn("отправлено сейчас: 0", self.run_gateway("send 7", letter()))
        self.assertEqual(self.mail.to(), ["vu@example.com", "anna@example.com", "boris@example.com"])
        self.clock += 24 * 3600
        self.assertIn("отправлено подписчикам: 3", self.run_gateway("send 7", letter()))
        self.assertEqual(self.mail.to()[3:], ["vera@example.com", "vu@example.com"])

    def test_unclear_result_is_never_repeated_and_pauses_the_mail(self):
        self.prepare()
        self.clock = NOON + 60
        self.mail.plan["anna@example.com"] = gateway.Unclear("письмо передавалось, но почтовый сервер оборвал разговор")
        with self.assertRaisesRegex(gateway.Unclear, "Отправлено сейчас: 0, осталось: 1"):
            self.run_gateway("send 7", letter())
        self.mail.plan.clear()
        with self.assertRaisesRegex(gateway.GatewayError, "почта на паузе до 09.01.2027 12:16"):
            self.run_gateway("send 7", letter())
        self.clock += gateway.PAUSE_NETWORK + 1
        answer = self.run_gateway("send 7", letter())
        self.assertIn("отправлено подписчикам: 1", answer)
        self.assertIn("итог неизвестен: 1", answer)
        self.assertEqual(self.mail.to().count("anna@example.com"), 0)
        self.assertEqual(self.mail.to().count("boris@example.com"), 1)

    def test_refused_address_does_not_stop_the_others_and_stays_on_the_server(self):
        self.prepare()
        self.clock = NOON + 60
        self.mail.plan["anna@example.com"] = gateway.Refused(550, b"5.1.1 no such user")
        answer = self.run_gateway("send 7", letter())
        self.assertIn("отправлено подписчикам: 1", answer)
        self.assertIn("почтовый сервер не принял: 1", answer)
        self.assertNotIn("anna", answer)
        entries = [json.loads(line) for line in (self.paths.state / "log").read_text().splitlines()]
        refused = [entry for entry in entries if entry["action"] == "send"][-1]["refused_addresses"]
        self.assertEqual(refused, {"anna@example.com": "550 5.1.1 no such user"})

    def test_journal_forgets_addresses_after_a_month(self):
        self.prepare()
        self.clock = NOON + 60
        self.mail.plan["anna@example.com"] = gateway.Refused(550, b"5.1.1 no such user")
        self.run_gateway("send 7", letter())
        journal = self.paths.state / "log"
        self.clock = NOON + (gateway.LOG_DAYS - 1) * 24 * 3600
        self.queue("a.json", "{не json")
        self.run_gateway("outbox")
        self.assertIn("anna@example.com", journal.read_text())
        self.clock = NOON + (gateway.LOG_DAYS + 1) * 24 * 3600
        self.queue("b.json", "{не json")
        self.run_gateway("outbox")
        entries = [json.loads(line) for line in journal.read_text().splitlines()]
        self.assertNotIn("anna@example.com", journal.read_text())
        self.assertEqual([entry["action"] for entry in entries], ["outbox", "outbox"])
        self.assertEqual(journal.stat().st_mode & 0o077, 0)

    def test_refusal_of_the_mailbox_stops_everything_for_a_day(self):
        self.prepare()
        self.clock = NOON + 60
        self.mail.plan["anna@example.com"] = gateway.NotSent("почтовый сервер отказался принять письмо: 554 spam", gateway.PAUSE_REFUSED)
        with self.assertRaisesRegex(gateway.NotSent, "554 spam"):
            self.run_gateway("send 7", letter())
        self.mail.plan.clear()
        opened = self.mail.opened
        self.queue("1.json", json.dumps({"to": "new@example.com", "key": "N" * 24}))
        # Пока идет пауза, шлюз к почте не обращается: ни выпуском, ни подтверждениями.
        self.clock += 23 * 3600
        with self.assertRaisesRegex(gateway.GatewayError, "почта на паузе"):
            self.run_gateway("send 7", letter())
        self.assertIn("почта на паузе", self.run_gateway("outbox"))
        self.assertEqual(self.mail.opened, opened)
        self.clock += 2 * 3600
        # Письмо, которое точно не ушло, после паузы отправляется.
        self.assertIn("отправлено подписчикам: 2", self.run_gateway("send 7", letter()))

    def test_three_refusals_in_a_row_look_like_a_block(self):
        self.people(anna="confirmed", boris="confirmed", vera="confirmed")
        self.prepare()
        self.clock = NOON + 60
        for address in KEYS:
            self.mail.plan[address] = gateway.Refused(554, b"5.7.1 rejected")
        with self.assertRaisesRegex(gateway.NotSent, "трем адресам подряд"):
            self.run_gateway("send 7", letter())
        self.assertIn("почта на паузе", self.run_gateway("status 7"))

    def test_old_issue_is_not_sent(self):
        self.prepare()
        self.clock = NOON + gateway.FRESH + 60
        with self.assertRaisesRegex(gateway.GatewayError, "выпуск устарел"):
            self.run_gateway("send 7", letter())

    def test_unsubscribed_before_sending_gets_nothing(self):
        self.prepare()
        self.people(anna="confirmed")
        self.clock = NOON + 60
        self.assertIn("отправлено подписчикам: 1", self.run_gateway("send 7", letter()))
        self.assertNotIn("boris@example.com", self.mail.to())

    def test_no_subscribers_closes_the_issue_without_letters(self):
        self.people(vera="pending")
        self.prepare()
        self.clock = NOON + 60
        self.assertIn("подтвержденных подписчиков нет", self.run_gateway("send 7", letter()))
        self.assertEqual(self.mail.to(), ["vu@example.com"])

    def test_outbox_sends_confirmation_letters_with_fixed_text(self):
        box = self.paths.site / "outbox"
        self.queue("1.json", json.dumps({"to": "New@Example.com", "key": "N" * 24, "subject": "чужая тема"}))
        self.queue("2.json", json.dumps({"to": "не адрес", "key": "N" * 24}))
        self.queue("3.json", "{")
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 1, отброшено 2")
        (to, message), = self.mail.sent
        self.assertEqual((to, message["To"], message["Subject"]), ("new@example.com", "new@example.com", "Подтвердите подписку на Дайджест ИИ"))
        link = "https://nowater.tech/digest/podtverzhdenie?k=" + "N" * 24
        self.assertIn(link, message.get_body(("plain",)).get_content())
        self.assertIn(f'href="{link}"', message.get_body(("html",)).get_content())
        self.assertEqual(list(box.glob("*.json")), [])
        self.assertEqual(self.run_gateway("outbox"), "очередь подтверждений пуста")

    def test_outbox_respects_the_daily_limit(self):
        self.addCleanup(setattr, gateway, "CONFIRM_PER_DAY", gateway.CONFIRM_PER_DAY)
        gateway.CONFIRM_PER_DAY = 1
        for n in (1, 2):
            self.queue(f"{n}.json", json.dumps({"to": f"new{n}@example.com", "key": "N" * 24}))
        self.assertIn("отправлено 1, отброшено 0, до завтра ждут 1", self.run_gateway("outbox"))
        self.assertIn("отправлено 0", self.run_gateway("outbox"))
        self.clock += 24 * 3600
        self.assertIn("отправлено 1", self.run_gateway("outbox"))
        self.assertEqual(self.mail.to(), ["new1@example.com", "new2@example.com"])

    def test_outbox_drops_requests_older_than_two_days(self):
        self.queue("1.json", json.dumps({"to": "new@example.com", "key": "N" * 24}))
        self.clock += gateway.OUTBOX_MAX_AGE + 60
        self.assertIn("отправлено 0, отброшено 1", self.run_gateway("outbox"))
        self.assertEqual(self.mail.sent, [])

    def test_own_words_of_the_gateway_follow_the_text_rules(self):
        message = gateway.confirmation({"from": "vu@example.com", "name": "Виктория Уткина"}, "new@example.com", "N" * 24)
        for part in (message.get_body(("plain",)).get_content(), message.get_body(("html",)).get_content()):
            for mark in ("ё", "—", "–", "«", "»", "помощ", "помога"):
                self.assertNotIn(mark, part)

    def test_bad_commands_and_pages_are_refused(self):
        for command in ("", "send", "send 0", "send 07", "send 7 8", "delete 7", "publish ../7", "outbox 7"):
            with self.assertRaises(gateway.GatewayError):
                self.run_gateway(command, PAGE)
        with self.assertRaisesRegex(gateway.GatewayError, "нет оформления"):
            self.run_gateway("publish 7", b"<!doctype html><p>page</p>")
        with self.assertRaisesRegex(gateway.GatewayError, "сначала опубликуйте страницу"):
            self.run_gateway("test 7", letter())


if __name__ == "__main__":
    unittest.main()

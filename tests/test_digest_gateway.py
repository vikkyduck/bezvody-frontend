"""Тесты шлюза рассылки "ЖЖ ИИ": deploy/digest_gateway.py.

    python3 -m unittest discover -s tests -p 'test_*.py'

Почтовый сервер подменен: письма складываются в список, настоящая почта не трогается. В ConnectionTest
работает настоящий smtplib, но вместо сети у него пара сокетов, на другом конце которой сценарий сервера.
"""

from __future__ import annotations

import html
import importlib.util
import io
import json
import os
import re
import shutil
import smtplib
import socket
import sys
import tempfile
import threading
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
        self.tried: list[str] = []
        self.plan: dict[str, Exception] = {}
        self.opened = 0   # сколько соединений шлюз открывал
        self.live = 0     # сколько открыто сейчас
        self.peak = 0     # сколько было открыто одновременно
        self.down: Exception | None = None       # не открывается ни одно соединение
        self.fail: dict[int, Exception] = {}     # не открывается соединение с этим номером
        # Что сервер отвечает о ящике отправителя: код и ответ. Исключение - спросить не удалось.
        self.own: tuple[int, str] | Exception = (250, "250 2.1.5 ok")
        self.asked: list[str] = []
        self.targets: list[str] = []    # на какой адрес шлюз спрашивал о приеме письма
        self.settings: list[dict] = []  # с какими настройками открывались соединения

    def __call__(self, settings: dict):
        if self.down:
            raise self.down
        self.opened += 1
        self.settings.append(settings)
        if self.opened in self.fail:
            raise self.fail[self.opened]
        self.live += 1
        self.peak = max(self.peak, self.live)
        return self

    def send(self, message, to: str) -> None:
        self.tried.append(to)
        if to in self.plan:
            raise self.plan[to]
        self.sent.append((to, message))

    def probe(self, address: str, to: str = "") -> tuple[int, str]:
        self.asked.append(address)
        self.targets.append(to or address)
        if isinstance(self.own, Exception):
            raise self.own
        return self.own

    def close(self) -> None:
        self.live -= 1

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
        self.addCleanup(self.connections_are_closed)
        self.clock = NOON - 3600  # суббота, 11:00 по Москве
        self.addCleanup(setattr, gateway, "BETWEEN", gateway.BETWEEN)
        gateway.BETWEEN = 0

    def connections_are_closed(self) -> None:
        """Шлюз держит одно соединение с почтовым сервером и закрывает каждое, которое открыл."""
        self.assertEqual((self.mail.live, self.mail.peak <= 1), (0, True))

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

    def request(self, n: int, refusal: bytes = b"", code: int = 554) -> str:
        """Заявка с сайта в очереди подтверждений. refusal - ответ, которым почтовый сервер откажет этому адресу."""
        address = f"new{n}@example.com"
        self.queue(f"{n}.json", json.dumps({"to": address, "key": "N" * 24}))
        if refusal:
            self.mail.plan[address] = gateway.Refused(code, refusal)
        return address

    def waiting(self) -> list[str]:
        return sorted(path.name for path in (self.paths.site / "outbox").glob("*.json"))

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
        self.assertEqual((to, message["To"], message["Subject"]), ("new@example.com", "new@example.com", "Подтвердите подписку на ЖЖ ИИ"))
        link = "https://nowater.tech/digest/podtverzhdenie?k=" + "N" * 24
        plain, page = message.get_body(("plain",)).get_content(), message.get_body(("html",)).get_content()
        self.assertIn(link, plain)
        self.assertIn(f'href="{link}"', page)
        # Решение Виктории от 01.01.2027: рассылка называется "ЖЖ ИИ" и выходит раз в месяц, 28-го числа.
        shown = html.unescape(re.sub(r"<[^>]+>", " ", page)).replace("\xa0", " ")
        for body in (plain, shown):
            self.assertIn("Письмо приходит 28-го числа каждого месяца", body)
            self.assertNotRegex(body, r"Дайджест|раз в неделю|суббот")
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

    def test_refused_request_cannot_stop_the_others_while_the_mailbox_works(self):
        # Посетитель оставил четыре адреса, которым почтовый сервер отказывает. За ними стоит обычная заявка.
        for n in (1, 2, 3, 4):
            self.request(n, b"5.7.1 rejected")
        self.request(5)
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 1, ждут своей очереди: 4")
        # Шлюз спросил о ящике отправителя на новом соединении. Сервер его принимает: дело в адресе из заявки.
        self.assertEqual((self.mail.opened, self.mail.asked), (2, ["vu@example.com"]))
        for _ in range(3):
            self.clock += 60
            self.assertIn("отправлено 0, отброшено 1", self.run_gateway("outbox"))
        self.clock += 60
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 1, отброшено 0")
        self.assertEqual(self.mail.to(), ["new5@example.com"])
        # Ни одной паузы: заявкой с формы не остановить ни выпуск, ни чужие письма подтверждения.
        for name in (gateway.PAUSE, gateway.CONFIRM_PAUSE):
            self.assertFalse((self.paths.state / name).exists(), name)
        self.assertFalse((self.paths.state / "outbox-refused").exists())
        # Отказ в суточный счет писем не идет: в нем только принятые письма.
        self.assertEqual(gateway.spent(self.paths, self.clock, "confirm"), 1)
        refused = [json.loads(line) for line in (self.paths.state / "log").read_text().splitlines() if "confirm-refused" in line]
        self.assertEqual([(entry["address"], entry["reply"]) for entry in refused][:1], [("new1@example.com", "554 5.7.1 rejected")])

    def test_mailbox_that_is_refused_itself_pauses_all_mail_and_keeps_the_queue(self):
        self.request(1, b"5.7.1 rejected")
        self.request(2)
        self.mail.own = (550, "550 5.7.1 <vu@example.com> sending limit exceeded")
        with self.assertRaisesRegex(gateway.NotSent, r"и на ящик отправителя: 550 5\.7\.1$"):
            self.run_gateway("outbox")
        # Ограничен сам ящик: заявки остаются в очереди без отметок, и вся почта шлюза ждет сутки.
        self.assertEqual(self.waiting(), ["1.json", "2.json"])
        self.assertFalse((self.paths.state / "outbox-refused").exists())
        opened = self.mail.opened
        self.assertIn("почта на паузе до 10.01.2027 11:10", self.run_gateway("outbox"))
        self.run_gateway("publish 7", PAGE)
        with self.assertRaisesRegex(gateway.GatewayError, "почта на паузе"):
            self.run_gateway("test 7", letter())
        self.assertEqual(self.mail.opened, opened)
        self.clock += gateway.PAUSE_REFUSED + 1
        self.mail.plan.clear()
        self.mail.own = (250, "250 ok")
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 2, отброшено 0")

    def test_pause_length_follows_the_answer_about_the_mailbox_itself(self):
        # Адресу из заявки отказано насовсем, а о ящике отправителя сервер просит зайти позже: пауза на час.
        self.request(1, b"5.7.1 rejected", 554)
        self.mail.own = (451, "451 4.7.1 try again later")
        with self.assertRaisesRegex(gateway.NotSent, "и на ящик отправителя: 451 4.7.1"):
            self.run_gateway("outbox")
        self.assertIn("почта на паузе до 09.01.2027 12:00", self.run_gateway("outbox"))
        # Наоборот: адресу отказано временно, а ящик отправителя сервер не принимает насовсем: пауза на сутки.
        self.clock += gateway.PAUSE_TEMPORARY + 1
        self.mail.plan["new1@example.com"] = gateway.Refused(451, b"4.7.1 try again later")
        self.mail.own = (550, "550 5.7.1 sending limit exceeded")
        with self.assertRaisesRegex(gateway.NotSent, "и на ящик отправителя: 550 5.7.1"):
            self.run_gateway("outbox")
        self.assertIn("почта на паузе до 10.01.2027 12:10", self.run_gateway("outbox"))
        self.assertEqual(self.waiting(), ["1.json"])

    def test_temporary_refusal_gives_the_request_one_more_try_in_an_hour(self):
        # Ящик получателя временно не принимает письма. Сервер и ящик отправителя работают.
        self.request(1, b"4.2.1 The recipient has exceeded message rate limit", 450)
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 0, ждут своей очереди: 1")
        self.assertEqual(self.waiting(), ["1.json"])
        # Заявка еще ждет письма: в журнале есть код ответа сервера, адреса нет.
        journal = (self.paths.state / "log").read_text()
        self.assertIn('"confirm-later"', journal)
        self.assertIn('"450 4.2.1"', journal)
        self.assertNotIn("new1@example.com", journal)
        self.request(2)
        self.clock += 60
        self.mail.tried.clear()
        # Очередь не ждет: новая заявка получает письмо через минуту, к прежней шлюз пока не возвращается.
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 1, отброшено 0, ждут своей очереди: 1")
        self.assertEqual(self.mail.tried, ["new2@example.com"])
        for name in (gateway.PAUSE, gateway.CONFIRM_PAUSE):
            self.assertFalse((self.paths.state / name).exists(), name)
        # Через час вторая попытка. Второй отказ заявку удаляет: человек может запросить письмо снова.
        self.clock += gateway.PAUSE_TEMPORARY
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 1")
        self.assertEqual(self.mail.tried, ["new2@example.com", "new1@example.com"])
        self.assertEqual(self.run_gateway("outbox"), "очередь подтверждений пуста")
        self.assertFalse((self.paths.state / "outbox-refused").exists())

    def test_question_about_the_mailbox_that_cannot_be_asked_pauses_only_the_queue(self):
        # Адресу из заявки отказано, а второе соединение для вопроса о ящике не открылось.
        self.request(1, b"5.7.1 rejected")
        self.request(2)
        self.mail.fail[2] = gateway.NotSent("не удалось подключиться к почтовому серверу smtp.example.com:465: TimeoutError", gateway.PAUSE_NETWORK)
        with self.assertRaisesRegex(gateway.Held, "О ящике отправителя шлюз не судит"):
            self.run_gateway("outbox")
        # Вся почта не ждет, заявка не удалена. Ждет только очередь, четверть часа.
        self.assertEqual(gateway.pause_left(self.paths, self.clock), "")
        self.assertIn("письма подтверждения на паузе до 09.01.2027 11:15", self.run_gateway("outbox"))
        self.assertEqual(self.waiting(), ["1.json", "2.json"])
        # После паузы первой идет заявка, на которой шлюз не останавливался.
        self.clock += gateway.PAUSE_NETWORK + 1
        self.mail.tried.clear()
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 1, отброшено 0, ждут своей очереди: 1")
        self.assertEqual(self.mail.tried, ["new2@example.com"])
        # Через час вторая попытка. Спросить о ящике снова не удалось: заявка удаляется, шлюз не ходит по кругу.
        self.clock += gateway.PAUSE_TEMPORARY
        self.mail.own = gateway.Broken("не удалось спросить почтовый сервер о ящике отправителя: SMTPServerDisconnected", gateway.PAUSE_NETWORK)
        with self.assertRaises(gateway.Held):
            self.run_gateway("outbox")
        self.assertEqual(self.waiting(), [])
        self.assertEqual(gateway.pause_left(self.paths, self.clock), "")

    def test_conversation_broken_on_a_request_does_not_stop_the_others(self):
        # Сервер оборвал разговор на заявке до передачи письма. Ящик отправителя он при этом принимает.
        self.request(1)
        self.request(2)
        self.mail.plan["new1@example.com"] = gateway.Broken("почтовый сервер оборвал разговор до передачи письма: SMTPServerDisconnected", gateway.PAUSE_NETWORK)
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 0, ждут своей очереди: 2")
        self.assertEqual(self.mail.asked, ["vu@example.com"])
        for name in (gateway.PAUSE, gateway.CONFIRM_PAUSE):
            self.assertFalse((self.paths.state / name).exists(), name)
        self.clock += 60
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 1, отброшено 0, ждут своей очереди: 1")
        # Через час вторая попытка. Второй обрыв заявку удаляет.
        self.clock += gateway.PAUSE_TEMPORARY
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 1")
        # Письмо этой заявки ни разу не передавалось: в суточный счет она не попала.
        self.assertEqual(gateway.spent(self.paths, self.clock, "confirm"), 1)

    def test_refused_sender_mailbox_pauses_all_mail_and_keeps_the_request(self):
        # Сервер не принял ящик отправителя еще до адреса из заявки: посетитель на это не влияет.
        self.request(1)
        self.mail.plan["new1@example.com"] = gateway.SenderRefused("почтовый сервер не принял ящик отправителя: 550 5.7.1", gateway.PAUSE_REFUSED, "550 5.7.1 limit")
        with self.assertRaisesRegex(gateway.NotSent, "не принял ящик отправителя"):
            self.run_gateway("outbox")
        self.assertIn("почта на паузе до 10.01.2027 11:10", self.run_gateway("outbox"))
        self.assertEqual((self.waiting(), self.mail.asked), (["1.json"], []))
        self.assertFalse((self.paths.state / "outbox-refused").exists())

    def test_refused_letter_pauses_only_the_queue_and_its_request_goes_last(self):
        # Сервер принял адрес, но не принял само письмо. Так выглядит и блокировка ящика, и отказ одному адресу.
        refused = gateway.NotSent("почтовый сервер отказался принять письмо: 554 5.7.1", gateway.PAUSE_REFUSED, "554 5.7.1 rejected")
        self.request(1)
        self.mail.plan["new1@example.com"] = refused
        with self.assertRaisesRegex(gateway.Held, "554 5.7.1"):
            self.run_gateway("outbox")
        self.assertEqual(self.waiting(), ["1.json"])
        self.assertIn("письма подтверждения на паузе до 10.01.2027 11:10", self.run_gateway("outbox"))
        # Выпуск от очереди не зависит: контрольная копия и письмо подписчикам уходят в свое время.
        self.assertEqual(gateway.pause_left(self.paths, self.clock), "")
        self.prepare()
        self.clock = NOON + 60
        self.assertIn("отправлено подписчикам: 2", self.run_gateway("send 7", letter()))
        self.assertIn("письма подтверждения на паузе", self.run_gateway("status 7"))
        # После паузы новая заявка идет первой. Ее письмо принято, значит ящик работает: отказ прежней
        # заявке очередь больше не останавливает.
        self.request(2)
        self.clock = NOON - 3600 + gateway.PAUSE_REFUSED + 1
        self.mail.tried.clear()
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 1, отброшено 1")
        self.assertEqual(self.mail.tried, ["new2@example.com", "new1@example.com"])
        self.assertEqual(gateway.pause_left(self.paths, self.clock, gateway.CONFIRM_PAUSE), "")
        # Заявка одна, и ее письмо не принято дважды. Другим письма не приняты, значит о заявке судить рано:
        # она остается, пока не выйдет срок очереди.
        self.request(3)
        self.mail.plan["new3@example.com"] = refused
        with self.assertRaises(gateway.Held):
            self.run_gateway("outbox")
        self.clock += gateway.PAUSE_REFUSED + 1
        with self.assertRaises(gateway.Held):
            self.run_gateway("outbox")
        self.assertEqual(self.waiting(), ["3.json"])
        self.assertEqual(gateway.pause_left(self.paths, self.clock), "")
        self.clock += gateway.PAUSE_REFUSED + 1
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 1")
        self.assertEqual(self.waiting(), [])

    def test_each_kind_of_stop_gives_the_request_its_own_second_try(self):
        later = gateway.NotSent("почтовый сервер отказался принять письмо: 451 4.7.1", gateway.PAUSE_TEMPORARY, "451 4.7.1 later")
        # Сначала сервер не принял само письмо, потом временно не принял адрес. Причины разные: вторая не
        # считается повтором первой, у заявки остается попытка.
        self.request(1)
        self.mail.plan["new1@example.com"] = later
        with self.assertRaises(gateway.Held):
            self.run_gateway("outbox")
        self.clock += gateway.PAUSE_TEMPORARY + 1
        self.mail.plan["new1@example.com"] = gateway.Refused(450, b"4.2.1 try again later")
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 0, ждут своей очереди: 1")
        marks = json.loads((self.paths.state / "outbox-refused").read_text())["later"]
        self.assertEqual(marks["1.json"]["why"], ["letter", "address"])
        # Повтор той же причины заявку удаляет.
        self.clock += gateway.PAUSE_TEMPORARY + 1
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 1")
        # В обратном порядке так же: после временного отказа адресу первый отказ принять письмо заявку не
        # удаляет, даже если другой заявке письмо только что принято.
        self.request(2, b"4.2.1 try again later", 450)
        self.run_gateway("outbox")
        self.clock += gateway.PAUSE_TEMPORARY + 1
        self.request(3)
        self.mail.plan["new2@example.com"] = later
        with self.assertRaises(gateway.Held):
            self.run_gateway("outbox")
        self.assertEqual((self.mail.to(), self.waiting()), (["new3@example.com"], ["2.json"]))

    def test_broken_conversation_in_the_queue_does_not_delay_the_issue(self):
        self.request(1)
        self.request(2)
        self.mail.plan["new1@example.com"] = gateway.Unclear("письмо передавалось, но почтовый сервер оборвал разговор: SMTPServerDisconnected")
        with self.assertRaisesRegex(gateway.Held, "оборвал разговор"):
            self.run_gateway("outbox")
        # Письмо могло уйти: заявка из очереди убрана и посчитана. Ждет четверть часа только очередь.
        self.assertEqual(self.waiting(), ["2.json"])
        self.assertEqual(gateway.spent(self.paths, self.clock, "confirm"), 1)
        self.assertIn("письма подтверждения на паузе до 09.01.2027 11:15", self.run_gateway("outbox"))
        self.assertEqual(gateway.pause_left(self.paths, self.clock), "")
        self.clock += gateway.PAUSE_NETWORK + 1
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 1, отброшено 0")

    def test_mail_server_that_does_not_answer_pauses_all_mail(self):
        self.request(1)
        self.mail.down = gateway.NotSent("не удалось подключиться к почтовому серверу", gateway.PAUSE_NETWORK)
        with self.assertRaises(gateway.NotSent):
            self.run_gateway("outbox")
        # Сбой связи до первой заявки от заявок не зависит: ждет вся почта шлюза, заявка на месте без отметки.
        self.assertEqual(self.waiting(), ["1.json"])
        self.assertFalse((self.paths.state / "outbox-refused").exists())
        self.assertIn("почта на паузе до 09.01.2027 11:15", self.run_gateway("outbox"))

    def test_address_with_other_letters_never_reaches_the_mail_server(self):
        bad = ["вася@example.com", "ivan@пример.com", "a..b@example.com", ".a@example.com", "a.@example.com", "a@-bad.com",
               "a@bad-.com", "a@b", "a b@example.com", "a@example.c0m", "a'b@example.com", f"{'a' * 65}@example.com"]
        for n, address in enumerate(bad):
            self.queue(f"{n:02d}.json", json.dumps({"to": address, "key": "N" * 24}))
        self.assertEqual(self.run_gateway("outbox"), f"письма со ссылкой подтверждения: отправлено 0, отброшено {len(bad)}")
        # До почтового сервера такой адрес не доходит и почту на паузу не ставит.
        self.assertEqual((self.mail.opened, self.mail.tried), (0, []))
        for name in (gateway.PAUSE, gateway.CONFIRM_PAUSE):
            self.assertEqual(gateway.pause_left(self.paths, self.clock, name), "")
        for good in ("o.k+tag_1%x-y@sub.example-domain.com", "user@xn--80akhbyknj4f.xn--p1ai", "a@b.ru", f"{'a' * 64}@example.com"):
            self.assertTrue(gateway.address_ok(good), good)
        # Попал такой адрес в список сайта - письмо выпуска ему не отправляется, остальным уходит.
        items = [{"email": "вася@example.com", "status": "confirmed", "key": "W" * 24, "confirmedAt": "2027-01-01T10:00:00Z"},
                 {"email": "anna@example.com", "status": "confirmed", "key": KEYS["anna@example.com"], "confirmedAt": "2027-01-02T10:00:00Z"}]
        (self.paths.site / "subscribers.json").write_text(json.dumps({"version": 1, "items": items}))
        self.assertEqual(gateway.subscribers(self.paths), [("anna@example.com", KEYS["anna@example.com"])])

    def test_journal_term_holds_when_nothing_is_sent(self):
        self.prepare()
        self.clock = NOON + 60
        self.mail.plan["anna@example.com"] = gateway.Refused(550, b"5.1.1 no such user")
        self.run_gateway("send 7", letter())
        journal = self.paths.state / "log"
        # Ни заявок, ни выпусков: журнал чистит обычный запуск по расписанию с пустой очередью.
        self.clock = NOON + (gateway.LOG_DAYS - 1) * 24 * 3600
        self.assertEqual(self.run_gateway("outbox"), "очередь подтверждений пуста")
        self.assertIn("anna@example.com", journal.read_text())
        self.clock = NOON + (gateway.LOG_DAYS + 1) * 24 * 3600
        self.assertEqual(self.run_gateway("outbox"), "очередь подтверждений пуста")
        self.assertNotIn("anna@example.com", journal.read_text())
        self.assertEqual(journal.stat().st_mode & 0o077, 0)

    def test_old_requests_leave_the_queue_during_a_pause_too(self):
        self.request(1)
        gateway.set_pause(self.paths, self.clock, 5 * 24 * 3600, "проверка")
        self.clock += gateway.OUTBOX_MAX_AGE + 60
        answer = self.run_gateway("outbox")
        self.assertIn("почта на паузе", answer)
        self.assertIn("В очереди подтверждений: 0", answer)
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.mail.opened, 0)

    def test_unfinished_issue_keeps_no_addresses_after_three_days(self):
        self.people(anna="confirmed", boris="confirmed", vera="confirmed")
        self.addCleanup(setattr, gateway, "ISSUE_PER_DAY", gateway.ISSUE_PER_DAY)
        gateway.ISSUE_PER_DAY = 2
        self.prepare()
        self.clock = NOON + 60
        self.assertIn("остальным (1) письмо уйдет завтра", self.run_gateway("send 7", letter()))
        started = self.paths.mark("7", "ledger")
        self.assertIn("anna@example.com", started.read_text())
        # Пока выпуск еще можно дослать, учет отправки на месте.
        self.clock = NOON + gateway.FRESH - 60
        self.run_gateway("tidy")
        self.assertTrue(started.exists())
        # Попытка перед самым концом срока его не продлевает: срок идет от начала отправки.
        gateway.record(self.paths, "7", "vera@example.com", "failed", self.clock)
        # Через трое суток после начала отправки выпуск уже не отправится: от учета остаются только числа.
        self.clock = NOON + 60 + gateway.FRESH + 60
        self.assertIn("в работе, отправлено 2", self.run_gateway("status 7"))
        self.assertTrue(started.exists())  # status только читает
        self.run_gateway("tidy")
        self.assertIn("отправлено 2, выпуск закрыт без досылки: прошло больше 3 суток", self.run_gateway("status 7"))
        self.assertFalse(started.exists())
        mark = json.loads(self.paths.mark("7", "sent").read_text())
        self.assertEqual((mark["sent"], mark["refused"], mark["unknown"], mark["stale"]), (2, 0, 0, True))
        with self.assertRaisesRegex(gateway.GatewayError, "уже отправлено"):
            self.run_gateway("send 7", letter())
        with self.assertRaisesRegex(gateway.GatewayError, "страницу после отправки не меняем"):
            self.run_gateway("publish 7", PAGE)
        closed = [json.loads(line) for line in (self.paths.state / "log").read_text().splitlines() if '"closed"' in line]
        self.assertEqual([(entry["number"], entry["sent"]) for entry in closed], [("7", 2)])
        for path in self.paths.state.iterdir():
            self.assertNotIn("@example.com", path.read_text(), path.name)

    def test_one_subscriber_with_a_temporary_refusal_does_not_hold_the_issue_for_the_others(self):
        self.prepare()
        self.clock = NOON + 60
        self.mail.plan["anna@example.com"] = gateway.Refused(450, b"4.2.1 The recipient has exceeded message rate limit")
        with self.assertRaisesRegex(gateway.NotSent, "Отправлено сейчас: 0, осталось: 2"):
            self.run_gateway("send 7", letter())
        # Через час адрес, на котором отправка остановилась, идет последним: остальные получают выпуск.
        self.clock += gateway.PAUSE_TEMPORARY + 1
        with self.assertRaisesRegex(gateway.NotSent, "Отправлено сейчас: 1, осталось: 1"):
            self.run_gateway("send 7", letter())
        self.assertEqual(self.mail.tried[-3:], ["anna@example.com", "boris@example.com", "anna@example.com"])
        self.assertEqual(self.mail.to(), ["vu@example.com", "boris@example.com"])
        self.clock += gateway.PAUSE_TEMPORARY + 1
        self.mail.plan.clear()
        self.assertIn("отправлено подписчикам: 2", self.run_gateway("send 7", letter()))
        self.assertEqual(self.mail.to().count("boris@example.com"), 1)

    def test_words_of_the_mail_server_stay_in_the_journal_of_the_gateway(self):
        # Почтовый сервер может назвать получателя в ответе, и не только адресом. В ответ шлюза, в запись
        # паузы и в status идет только код ответа. Слова сервера целиком остаются в журнале шлюза.
        words = "user anna in domain example.com is over quota, <anna@example.com>"
        self.prepare()
        self.clock = NOON + 60
        self.mail.plan["anna@example.com"] = gateway.Refused(451, f"4.7.1 {words}".encode())
        with self.assertRaises(gateway.NotSent) as failed:
            self.run_gateway("send 7", letter())
        self.assertIn("временно не принимает письма: 451 4.7.1. Отправлено сейчас: 0", str(failed.exception))
        seen = [str(failed.exception), (self.paths.state / gateway.PAUSE).read_text(), self.run_gateway("status 7")]
        self.assertIn("почта на паузе", seen[-1])
        # То же с ответом о ящике отправителя.
        self.clock += gateway.PAUSE_TEMPORARY + 1
        self.request(1, f"5.7.1 {words}".encode())
        self.mail.own = (550, f"550 5.7.1 {words}")
        with self.assertRaises(gateway.NotSent) as blocked:
            self.run_gateway("outbox")
        seen += [str(blocked.exception), (self.paths.state / gateway.PAUSE).read_text(), self.run_gateway("status 7")]
        for text in seen:
            for mark in ("anna", "example.com", "quota"):
                self.assertNotIn(mark, text)
        self.assertEqual((self.paths.state / "log").read_text().count(words), 2)

    def test_refused_control_copy_pauses_the_mail(self):
        # Сервер не принял письмо на сам ящик отправителя: так выглядит ограничение ящика. Шлюз ждет, а не
        # повторяет попытку при каждом заходе наблюдателя.
        self.run_gateway("publish 7", PAGE)
        self.mail.plan["vu@example.com"] = gateway.Refused(550, b"5.7.1 sending limit exceeded")
        with self.assertRaisesRegex(gateway.NotSent, r"не принял адрес отправителя: 550 5\.7\.1$"):
            self.run_gateway("test 7", letter())
        opened = self.mail.opened
        with self.assertRaisesRegex(gateway.GatewayError, "почта на паузе до 10.01.2027 11:10"):
            self.run_gateway("test 7", letter())
        self.assertEqual(self.mail.opened, opened)
        # После временного отказа пауза на час.
        self.clock += gateway.PAUSE_REFUSED + 1
        self.mail.plan["vu@example.com"] = gateway.Refused(451, b"4.7.1 try again later")
        with self.assertRaises(gateway.NotSent):
            self.run_gateway("test 7", letter())
        self.assertIn("почта на паузе до 10.01.2027 12:10", self.run_gateway("status 7"))

    def test_conversation_broken_before_the_letter_is_retried_for_that_subscriber(self):
        # Разговор оборвался до передачи письма: оно точно не ушло, адрес получит его после паузы.
        self.prepare()
        self.clock = NOON + 60
        self.mail.plan["anna@example.com"] = gateway.Broken("почтовый сервер оборвал разговор до передачи письма: SMTPServerDisconnected", gateway.PAUSE_NETWORK)
        with self.assertRaisesRegex(gateway.NotSent, "Отправлено сейчас: 0, осталось: 2"):
            self.run_gateway("send 7", letter())
        self.mail.plan.clear()
        self.clock += gateway.PAUSE_NETWORK + 1
        answer = self.run_gateway("send 7", letter())
        self.assertIn("отправлено подписчикам: 2", answer)
        self.assertNotIn("итог неизвестен", answer)
        self.assertEqual(sorted(self.mail.to()), ["anna@example.com", "boris@example.com", "vu@example.com", "vu@example.com"])

    def test_subscriber_with_a_temporary_refusal_waits_behind_the_daily_limit(self):
        self.people(anna="confirmed", boris="confirmed", vera="confirmed")
        self.addCleanup(setattr, gateway, "ISSUE_PER_DAY", gateway.ISSUE_PER_DAY)
        gateway.ISSUE_PER_DAY = 2
        self.prepare()
        self.clock = NOON + 60
        self.mail.plan["anna@example.com"] = gateway.Refused(450, b"4.2.1 try again later")
        with self.assertRaises(gateway.NotSent):
            self.run_gateway("send 7", letter())
        self.mail.plan.clear()
        self.clock += gateway.PAUSE_TEMPORARY + 1
        # Суточного лимита хватает на двоих: первыми идут те, на ком отправка не останавливалась.
        self.assertIn("остальным (1) письмо уйдет завтра", self.run_gateway("send 7", letter()))
        self.assertEqual(self.mail.to()[1:], ["boris@example.com", "vera@example.com"])
        self.clock += 24 * 3600
        self.assertIn("отправлено подписчикам: 3", self.run_gateway("send 7", letter()))
        for address in KEYS:
            self.assertEqual(self.mail.to().count(address), 1, address)

    def test_tidy_keeps_the_terms_and_never_talks_to_the_mail_server(self):
        self.prepare()
        self.clock = NOON + 60
        self.mail.plan["anna@example.com"] = gateway.Refused(550, b"5.1.1 no such user")
        self.run_gateway("send 7", letter())
        opened = self.mail.opened
        (self.paths.config / "mail.json").unlink()  # настройки почты этой команде не нужны
        gateway.set_pause(self.paths, self.clock, 3600, "проверка")
        gateway.set_pause(self.paths, self.clock, 3600, "проверка", gateway.CONFIRM_PAUSE)
        self.request(1)
        self.queue("2.json", json.dumps({"to": "вася@example.com", "key": "N" * 24}))
        journal = self.paths.state / "log"
        self.assertIn("anna@example.com", journal.read_text())
        # Рассылка остановлена: очередь не разбирается. Раз в час работает только эта команда.
        self.assertEqual(self.run_gateway("tidy"), "сроки хранения проверены")
        self.assertEqual(self.waiting(), ["1.json"])
        self.clock += gateway.OUTBOX_MAX_AGE + 60
        self.assertEqual(self.run_gateway("tidy"), "сроки хранения проверены")
        self.assertEqual(self.waiting(), [])
        # Паузы кончились: записи с причиной удалены.
        self.assertFalse((self.paths.state / gateway.PAUSE).exists())
        self.assertFalse((self.paths.state / gateway.CONFIRM_PAUSE).exists())
        self.clock = NOON + (gateway.LOG_DAYS + 1) * 24 * 3600
        self.run_gateway("tidy")
        self.assertNotIn("anna@example.com", journal.read_text())
        self.assertEqual(self.mail.opened, opened)

    def test_ledger_left_next_to_the_sent_mark_is_removed_at_once(self):
        self.prepare()
        self.clock = NOON + 60
        self.run_gateway("send 7", letter())
        # Сбой между отметкой об отправке и удалением учета: учет с адресами остался на диске.
        gateway.record(self.paths, "7", "anna@example.com", "sent", self.clock)
        mark = self.paths.mark("7", "sent").read_text()
        self.run_gateway("tidy")
        self.assertFalse(self.paths.mark("7", "ledger").exists())
        self.assertEqual(self.paths.mark("7", "sent").read_text(), mark)

    def test_stale_issue_gets_its_mark_before_the_ledger_is_removed(self):
        self.people(anna="confirmed", boris="confirmed", vera="confirmed")
        self.addCleanup(setattr, gateway, "ISSUE_PER_DAY", gateway.ISSUE_PER_DAY)
        gateway.ISSUE_PER_DAY = 2
        self.prepare()
        self.clock = NOON + 60
        self.run_gateway("send 7", letter())
        started, mark = self.paths.mark("7", "ledger"), self.paths.mark("7", "sent")
        self.clock += gateway.FRESH + 60
        # Запуск оборвался сразу после записи отметки: учет с адресами еще на диске.
        write = gateway.write_atomic
        self.addCleanup(setattr, gateway, "write_atomic", write)

        def cut(target: Path, data: bytes, mode: int) -> None:
            write(target, data, mode)
            if target == mark:
                raise KeyboardInterrupt

        gateway.write_atomic = cut
        with self.assertRaises(KeyboardInterrupt):
            self.run_gateway("tidy")
        gateway.write_atomic = write
        self.assertEqual((mark.exists(), started.exists()), (True, True))
        # Выпуск уже закрыт для отправки, а следующий запуск убирает учет.
        with self.assertRaisesRegex(gateway.GatewayError, "уже отправлено"):
            self.run_gateway("send 7", letter())
        self.assertFalse(started.exists())

    def test_status_only_reads(self):
        # status запускают и руками, от другого пользователя: он ничего не пишет и не удаляет.
        self.prepare()
        (self.paths.state / ".log.4242.tmp").write_text("остаток сбоя")
        gateway.set_pause(self.paths, self.clock, 3600, "проверка")
        self.clock += 40 * 24 * 3600  # пауза кончилась, строкам журнала больше 30 дней

        def snapshot() -> dict:
            return {item.name: (item.read_bytes(), item.stat().st_mtime_ns) for item in self.paths.state.iterdir() if item.name != "lock"}

        before = snapshot()
        self.assertIn("почта работает", self.run_gateway("status 7"))
        self.assertEqual(snapshot(), before)
        self.run_gateway("tidy")
        self.assertNotEqual(snapshot(), before)

    def test_damaged_ledger_stops_the_issue_and_nothing_else(self):
        self.prepare()
        self.clock = NOON + 60
        started = self.paths.mark("7", "ledger")
        started.write_bytes(b"\xff\xfe not a record\n")
        os.utime(started, (self.clock, self.clock))
        # По такому учету не видно, кому письмо уже ушло: выпуск не отправляется, остальное работает.
        with self.assertRaisesRegex(gateway.GatewayError, "учет отправки выпуска 7 не читается"):
            self.run_gateway("send 7", letter())
        self.assertEqual(self.mail.to(), ["vu@example.com"])
        self.assertEqual(self.run_gateway("outbox"), "очередь подтверждений пуста")
        self.assertIn("в работе, отправлено 0", self.run_gateway("status 7"))
        self.assertTrue(started.exists())
        # Через трое суток шлюз закрывает и такой учет: адреса не остаются на диске.
        self.clock += gateway.FRESH + 60
        self.assertEqual(self.run_gateway("tidy"), "сроки хранения проверены")
        self.assertFalse(started.exists())
        self.assertTrue(json.loads(self.paths.mark("7", "sent").read_text())["stale"])

    def test_cut_ledger_line_does_not_swallow_the_next_record(self):
        # Запуск оборвали на середине записи. Следующая запись начинается с новой строки и читается.
        started = self.paths.mark("7", "ledger")
        started.write_text('{"a": "anna@example.com", "s": "sent", "t": 1}\n{"a": "boris@example.com", "s": "sen')
        gateway.record(self.paths, "7", "vera@example.com", "sending", self.clock)
        gateway.record(self.paths, "7", "vera@example.com", "sent", self.clock)
        self.assertEqual(gateway.ledger(self.paths, "7"), {"anna@example.com": "sent", "vera@example.com": "sent"})
        self.assertEqual(len(started.read_text().splitlines()), 4)

    def test_leftovers_of_a_broken_write_are_removed(self):
        # Обрыв записи журнала оставляет его временную копию с адресами.
        stray = [self.paths.state / ".log.4242.tmp", self.paths.state / ".7.sent.4242.tmp"]
        for path in stray:
            path.write_text('{"address": "anna@example.com"}')
        keep = self.paths.state / "watch.log"
        keep.write_text("журнал наблюдателя")
        self.assertEqual(self.run_gateway("outbox"), "очередь подтверждений пуста")
        self.assertEqual([path.exists() for path in stray], [False, False])
        self.assertTrue(keep.exists())

    def test_spoiled_records_do_not_stop_the_gateway(self):
        deep = "[" * 100000 + "]" * 100000
        for content, paused in (('{"until": NaN, "why": "x"}', False), ('{"until": "скоро"}', False), ("{", False), (deep, False),
                                ('{"until": ' + "9" * 400 + ', "why": "x"}', False),
                                ('{"until": 1e300, "why": "x"}', True), ('{"until": Infinity, "why": "x"}', True)):
            (self.paths.state / gateway.PAUSE).write_text(content)
            self.assertEqual("почта на паузе до" in self.run_gateway("status 7"), paused, content[:40])
            self.assertEqual("почта на паузе до" in gateway.pause_left(self.paths, self.clock), paused, content[:40])
        (self.paths.state / "outbox-refused").write_text(
            '{"later": {"1.json": "скоро", "2.json": NaN, "3.json": {"at": ' + "9" * 400 + ', "why": ["address"]}, "4.json": {"at": 1, "why": 5}}}')
        for n in (1, 2, 3, 4):
            self.request(n)
        self.assertEqual(self.run_gateway("outbox"), "почта на паузе до 06.01.2037 11:00 по Москве: x. В очереди подтверждений: 4")
        (self.paths.state / gateway.PAUSE).unlink()
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 4, отброшено 0")
        # Время записи в учете испорчено: по такой строке шлюз о сроке выпуска не судит и выпуск не закрывает.
        self.prepare()
        self.clock = NOON + 60
        started = self.paths.mark("7", "ledger")
        started.write_text('{"a": "anna@example.com", "s": "sent", "t": NaN}\n{"a": "x@example.com", "s": "sent", "t": ' + "9" * 400 + '}\n'
                           + deep + '\n{"a": "boris@example.com", "s": "sending", "t": %d}\n' % self.clock)
        self.run_gateway("tidy")
        self.assertTrue(started.exists())
        self.assertEqual(gateway.ledger(self.paths, "7")["boris@example.com"], "sending")

    def test_own_words_of_the_gateway_follow_the_text_rules(self):
        mail = {"from": "vu@example.com", "name": "Виктория Уткина", "contact": "author@example.com"}
        self.addCleanup(setattr, gateway, "TASK_FORM", gateway.TASK_FORM)
        gateway.TASK_FORM = "https://forms.example.com/task"
        for message in (gateway.confirmation(mail, "new@example.com", "N" * 24), gateway.welcome(mail, "new@example.com", "N" * 24, URL)):
            text, page = self.parts(message)
            # Слова письма: текст и то, что человек видит в верстке. Точка с запятой в самой разметке - не слова.
            for part in (text, self.shown(page)):
                for mark in ("ё", "—", "–", "«", "»", ";", "помощ", "помога"):
                    self.assertNotIn(mark, part)

    def test_confirmation_letter_has_an_unsubscribe_link_in_its_footer(self):
        """Ссылка отписки стоит в подвале каждого письма: решение Виктории от 01.01.2027."""
        key = "N" * 24
        message = gateway.confirmation({"from": "vu@example.com", "name": "Виктория Уткина"}, "new@example.com", key)
        confirm, off = f"{gateway.CONFIRM}?k={key}", f"{UNSUBSCRIBE}?k={key}"
        text, page = message.get_body(("plain",)).get_content(), message.get_body(("html",)).get_content()
        # В тексте подвал - последние строки: что делает ссылка, слова ссылки и сама ссылка.
        self.assertEqual(text.rstrip("\n").splitlines()[-3:], [gateway.CONFIRM_FOOT, gateway.CONFIRM_OFF, off])
        # В верстке ссылок две: кнопка подтверждения и отписка после подписи.
        self.assertEqual(re.findall(r'href="([^"]+)"', page), [confirm, off])
        self.assertLess(page.index("Виктория Уткина</p>"), page.index(f'href="{off}"'))
        self.assertIn(f">{gateway.CONFIRM_OFF}</a>", page)
        # Строка подвала в верстке - те же слова, что в тексте.
        self.assertIn(f">{gateway.CONFIRM_FOOT}</p>", page.replace("&nbsp;", " "))
        # Срок в подвале тот же, что в письме и у сайта: заявка без подтверждения живет 7 дней.
        self.assertIn("Ссылка действует 7 дней", text)
        self.assertIn("export const PENDING_DAYS = 7;", (ROOT / "src" / "lib" / "digest.ts").read_text(encoding="utf-8"))
        self.assertNotIn("{", page.split("</head>")[1])  # все подстановки сделаны
        # Слова ссылки те же, что в письме выпуска.
        self.assertIn(f'FOOT_LINK = "{gateway.CONFIRM_OFF}"', (ROOT / "digest" / "render.py").read_text(encoding="utf-8"))
        # Кнопки отписки почтовой программе письмо не дает: ее запрос удалил бы заявку мимо кнопки на странице,
        # а удаленную заявку человек уже не подтвердит. Рассылкой письмо подтверждения не помечено.
        self.assertIsNone(message["List-Unsubscribe"])
        self.assertIsNone(message["List-Unsubscribe-Post"])
        self.assertIsNone(message["Precedence"])
        self.assertIsNone(message["List-Id"])
        self.assertEqual(message["To"], "new@example.com")
        # Оформление прежнее: три цвета и те же размеры шрифта.
        self.assertEqual(set(re.findall(r"#[0-9A-Fa-f]{6}", page)), {"#131417", "#EEF2F8", "#E4A9CE"})
        self.assertEqual(set(re.findall(r"font-size:(\d+)px", page)), {"13", "17", "26"})

    # ---------- приветственное письмо ----------

    # Текст Виктории от 01.01.2027, слово в слово. Под абзацем о форме и под подписями ссылок стоят адреса.
    WELCOME_TEXT = """Здравствуйте,
Спасибо за доверие и подписку на "ЖЖ ИИ". Выпуски выходят каждое 28-е число месяца

Если у вас есть рабочая задача для ИИ, заполните форму, и в следующих выпусках я предложу решение на обезличенный запрос
https://forms.example.com/task

Идеи, вопросы и комментарии присылайте на мой личный ящик author@example.com

Мне ценно каждое письмо, ведь в этом и есть смысл ЖЖ: живой обмен опытом и мнениями
До скорого!

Виктория Уткина
Владелица бюро "Без Воды"

Пример выпуска
https://nowater.tech/digest/7

Отписаться в 1 клик
https://nowater.tech/digest/otpiska?k=AAAAAAAAAAAAAAAAAAAAAAAA
"""

    def hello(self, n: int, name: str = "anna", key: str = "") -> str:
        """Заявка сайта на приветственное письмо: файл с окончанием welcome в той же очереди."""
        address = f"{name}@example.com"
        self.queue(f"{n}.welcome", json.dumps({"to": address, "key": key or KEYS[address]}))
        return address

    def greetings(self) -> list[str]:
        return sorted(path.name for path in (self.paths.site / "outbox").glob("*.welcome"))

    @staticmethod
    def parts(message) -> tuple[str, str]:
        return message.get_body(("plain",)).get_content(), message.get_body(("html",)).get_content()

    @staticmethod
    def shown(page: str) -> str:
        """Слова верстки, как их видит человек: без разметки, абзац и перенос строки дают пробел."""
        body = re.sub(r"<br>|</p>", " ", page.split("</head>")[1])
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", body)).replace("\xa0", " ")).strip()

    def test_welcome_letter_carries_the_words_of_the_owner(self):
        """Приветственное письмо после подтверждения подписки: текст Виктории от 01.01.2027, шлюз добавляет только ссылки."""
        self.addCleanup(setattr, gateway, "TASK_FORM", gateway.TASK_FORM)
        gateway.TASK_FORM = "https://forms.example.com/task"
        mail = {"from": "digest@news.example.com", "name": "Виктория Уткина", "contact": "author@example.com"}
        key = KEYS["anna@example.com"]
        message = gateway.welcome(mail, "anna@example.com", key, URL)
        off = f"{UNSUBSCRIBE}?k={key}"
        self.assertEqual((message["Subject"], message["To"]), ("ЖЖ ИИ: подписка подтверждена", "anna@example.com"))
        text, page = self.parts(message)
        self.assertEqual(text, self.WELCOME_TEXT)
        # В верстке те же слова в том же порядке. Своих слов шлюз не добавляет: сверху имя сайта, между ссылками черта.
        words = [line for line in self.WELCOME_TEXT.splitlines() if line and not line.startswith("https://")]
        self.assertEqual(self.shown(page), "NOWATER.TECH " + " ".join(words[:-2]) + " Пример выпуска | Отписаться в 1 клик")
        # Ссылок четыре, по порядку текста: форма, личный ящик, пример выпуска, отписка.
        self.assertEqual(re.findall(r'href="([^"]+)"', page), ["https://forms.example.com/task", "mailto:author@example.com", URL, off])
        for words_of_link in ("заполните форму", "author@example.com", "Пример выпуска", "Отписаться в&nbsp;1&nbsp;клик"):
            self.assertIn(f">{words_of_link}</a>", page)
        self.assertNotIn("{", page.split("</head>")[1])
        # Почтовая программа показывает свою кнопку отписки. Письмо личное: рассылкой оно не помечено.
        self.assertEqual((message["List-Unsubscribe"], message["List-Unsubscribe-Post"]), (f"<{off}>", "List-Unsubscribe=One-Click"))
        self.assertEqual((message["Precedence"], message["List-Id"]), (None, None))
        # Оформление как у письма подтверждения: три цвета, верстка без картинок и скриптов.
        self.assertEqual(set(re.findall(r"#[0-9A-Fa-f]{6}", page)), {"#131417", "#EEF2F8", "#E4A9CE"})
        self.assertEqual(set(re.findall(r"font-size:(\d+)px", page)), {"13", "17"})
        self.assertNotRegex(page, r"<img|<script|<style|<link|@import|url\(")

    def test_only_letters_to_confirmed_subscribers_carry_the_one_click_headers(self):
        """Кнопка отписки почтовой программы отписывает без страницы сайта. Ее получают только письма
        подтвердившим: приветственное и письмо выпуска. Заявку без подтверждения удаляет кнопка на странице."""
        mail = {"from": "vu@example.com", "name": "Виктория Уткина"}
        key = KEYS["anna@example.com"]
        off = f"{UNSUBSCRIBE}?k={key}"
        asked = gateway.confirmation(mail, "anna@example.com", key)
        hello = gateway.welcome(mail, "anna@example.com", key)
        self.assertEqual((asked["List-Unsubscribe"], asked["List-Unsubscribe-Post"]), (None, None))
        self.assertEqual((hello["List-Unsubscribe"], hello["List-Unsubscribe-Post"]), (f"<{off}>", "List-Unsubscribe=One-Click"))
        # Ссылка отписки в подвале письма подтверждения остается: по ней открывается страница с кнопкой.
        self.assertIn(off, asked.get_body(("plain",)).get_content())
        self.assertIn(f'href="{off}"', asked.get_body(("html",)).get_content())
        # Письмо выпуска: заголовки стоят у письма каждому подписчику.
        self.prepare()
        self.clock = NOON + 60
        self.run_gateway("send 7", letter())
        issue = [message for to, message in self.mail.sent if to == "anna@example.com"][-1]
        self.assertEqual((issue["List-Unsubscribe"], issue["List-Unsubscribe-Post"]), (f"<{off}>", "List-Unsubscribe=One-Click"))
        # Правило записано для следующих правок.
        self.assertIn("нет заголовков отписки в один клик", (ROOT / "AGENTS.md").read_text(encoding="utf-8"))

    def test_welcome_letter_keeps_only_the_parts_that_are_ready(self):
        """Пока нет формы для задач, выпуска для примера и личного ящика в настройках, письмо эти части пропускает."""
        self.addCleanup(setattr, gateway, "TASK_FORM", gateway.TASK_FORM)
        gateway.TASK_FORM = ""
        key = KEYS["anna@example.com"]
        off = f"{UNSUBSCRIBE}?k={key}"
        text, page = self.parts(gateway.welcome({"from": "vu@example.com", "name": "Виктория Уткина"}, "anna@example.com", key))
        self.assertEqual(text, "\n".join([
            "Здравствуйте,", 'Спасибо за доверие и подписку на "ЖЖ ИИ". Выпуски выходят каждое 28-е число месяца', "",
            "Мне ценно каждое письмо, ведь в этом и есть смысл ЖЖ: живой обмен опытом и мнениями", "До скорого!", "",
            "Виктория Уткина", 'Владелица бюро "Без Воды"', "", "Отписаться в 1 клик", off, ""]))
        self.assertEqual(re.findall(r'href="([^"]+)"', page), [off])
        for absent in ("форму", "личный ящик", "Пример выпуска", "|", "vu@example.com"):
            self.assertNotIn(absent, self.shown(page))

    def test_welcome_goes_once_and_only_to_an_address_from_the_base(self):
        self.hello(1)                          # подтвержденный адрес со своим ключом
        self.hello(2, "vera")                  # адрес есть в файле сайта, но не подтвержден
        self.hello(3, "boris", key="X" * 24)   # ключ не тот, что в базе
        self.queue("4.welcome", json.dumps({"to": "stranger@example.com", "key": "N" * 24}))
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 3, приветственные письма: отправлено 1")
        (to, message), = self.mail.sent
        self.assertEqual((to, message["To"], message["Subject"]), ("anna@example.com", "anna@example.com", "ЖЖ ИИ: подписка подтверждена"))
        self.assertEqual(self.greetings(), [])
        self.assertEqual(self.run_gateway("outbox"), "очередь подтверждений пуста")
        # Адресов, которым приветствие не ушло, в журнале шлюза нет.
        journal = (self.paths.state / "log").read_text(encoding="utf-8")
        for address in ("anna@example.com", "vera@example.com", "boris@example.com", "stranger@example.com"):
            self.assertNotIn(address, journal)

    def test_welcome_waits_while_the_base_cannot_be_read(self):
        (self.paths.site / "subscribers.json").write_text("{")
        self.hello(1)
        self.request(2)
        # По базе шлюз сверяет адрес приветствия. Письмо подтверждения от базы не зависит и уходит.
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 1, отброшено 0, ждут своей очереди: 1")
        self.assertEqual((self.mail.to(), self.greetings()), (["new2@example.com"], ["1.welcome"]))
        self.people(anna="confirmed")
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 0, приветственные письма: отправлено 1")

    def test_welcome_letters_count_as_letters_to_subscribers(self):
        """Суточные лимиты ящика от приветственных писем не растут: они идут в общий счет с письмами выпуска."""
        for name in ("WELCOME_PER_DAY", "ISSUE_PER_DAY"):
            self.addCleanup(setattr, gateway, name, getattr(gateway, name))
        gateway.WELCOME_PER_DAY = 1
        self.hello(1)
        self.hello(2, "boris")
        self.request(3)
        # Свой лимит приветствий исчерпан на первом письме. Письмо подтверждения от него не зависит.
        self.assertEqual(self.run_gateway("outbox"),
                         "письма со ссылкой подтверждения: отправлено 1, отброшено 0, приветственные письма: отправлено 1, ждут своей очереди: 1")
        self.assertEqual(self.mail.to(), ["anna@example.com", "new3@example.com"])
        self.assertEqual([gateway.spent(self.paths, self.clock, kind) for kind in ("welcome", "issue", "confirm")], [1, 1, 1])
        # Общий счет: выпуску в этот день достается на одно письмо меньше.
        gateway.WELCOME_PER_DAY, gateway.ISSUE_PER_DAY = 40, 2
        self.prepare()
        self.clock = NOON + 60
        self.assertIn("отправлено сейчас: 1, всего: 1 из 2. Суточный лимит ящика исчерпан", self.run_gateway("send 7", letter()))
        # И наоборот: после писем выпуска приветствие ждет следующих суток.
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 0, ждут своей очереди: 1")
        self.assertEqual(self.greetings(), ["2.welcome"])
        self.clock += 24 * 3600
        self.assertIn("приветственные письма: отправлено 1", self.run_gateway("outbox"))
        # Предел ящика в сутки прежний: письма подписчикам и письма подтверждения.
        self.assertEqual((gateway.CONFIRM_PER_DAY, gateway.WELCOME_PER_DAY), (40, 40))

    def test_welcome_requests_keep_the_two_day_term(self):
        self.hello(1)
        self.clock += gateway.OUTBOX_MAX_AGE + 60
        self.assertEqual(self.run_gateway("tidy"), "сроки хранения проверены")
        self.assertEqual((self.greetings(), self.mail.sent), ([], []))

    def test_refused_welcome_is_dropped_and_stays_in_the_journal_of_the_gateway(self):
        self.hello(1)
        self.mail.plan["anna@example.com"] = gateway.Refused(550, b"5.1.1 <anna@example.com> no such user")
        self.assertEqual(self.run_gateway("outbox"), "письма со ссылкой подтверждения: отправлено 0, отброшено 1")
        entries = [json.loads(line) for line in (self.paths.state / "log").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([entry["action"] for entry in entries], ["welcome-refused", "outbox"])
        self.assertEqual(self.greetings(), [])

    def test_sample_link_needs_a_named_and_published_issue(self):
        self.addCleanup(setattr, gateway, "SAMPLE_ISSUE", gateway.SAMPLE_ISSUE)
        gateway.SAMPLE_ISSUE = 0
        self.assertEqual(gateway.sample_page(self.paths), "")  # выпуск не назван
        gateway.SAMPLE_ISSUE = 7
        self.assertEqual(gateway.sample_page(self.paths), "")  # выпуск назван, но страницы на сайте нет
        self.hello(1)
        self.run_gateway("outbox")
        self.run_gateway("publish 7", PAGE)
        self.hello(2, "boris")
        self.run_gateway("outbox")
        (_, first), (_, second) = self.mail.sent
        self.assertEqual([URL in "".join(self.parts(message)) for message in (first, second)], [False, True])
        self.assertIn(f'<a href="{URL}"', self.parts(second)[1])

    def test_personal_mailbox_of_the_author_comes_from_the_mail_settings(self):
        """Личный ящик автора записан в настройках почты на сервере: в репозитории его нет."""
        (self.paths.config / gateway.OWN_MAIL).write_text(json.dumps({**self.OWN, "contact": "author@example.com"}))
        self.hello(1)
        self.run_gateway("outbox")
        text, page = self.parts(self.mail.sent[0][1])
        self.assertIn("Идеи, вопросы и комментарии присылайте на мой личный ящик author@example.com\n", text)
        self.assertIn('href="mailto:author@example.com"', page)
        # Без этой строки в настройках абзаца нет: адрес отправителя и адрес для ответов личным ящиком шлюз не называет.
        (self.paths.config / gateway.OWN_MAIL).write_text(json.dumps(self.OWN))
        self.hello(2, "boris")
        self.run_gateway("outbox")
        text, page = self.parts(self.mail.sent[1][1])
        for address in ("личный ящик", "vu@example.com", "owner@example.com", "mailto:"):
            self.assertNotIn(address, text + page)
        # В коде шлюза адресов почты нет совсем.
        source = (ROOT / "deploy" / "digest_gateway.py").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", source), [])

    def test_welcome_settings_agree_with_the_site(self):
        site = (ROOT / "src" / "lib" / "digest.ts").read_text(encoding="utf-8")
        # Ссылка "Пример выпуска" на странице подписки и в письме ведет на один выпуск.
        self.assertIn(f"export const SAMPLE_ISSUE: number = {gateway.SAMPLE_ISSUE};", site)
        # День выпуска в письме тот же, что у сайта.
        self.assertIn("export const ISSUE_DAY = 28;", site)
        self.assertIn("каждое 28-е число месяца", gateway.WELCOME_THANKS)
        # Форма для задач - пусто или адрес с шифрованием.
        self.assertRegex(gateway.TASK_FORM, r"^(https://[^\s\"<>]+)?$")
        # Сайт кладет заявку на приветствие с тем же окончанием, которое читает шлюз.
        store = (ROOT / "src" / "lib" / "server-digest-store.ts").read_text(encoding="utf-8")
        self.assertIn(f'enqueue(next.welcome, now, "{gateway.WELCOME[1:]}")', store)

    OWN = {"host": "smtp.service.example", "port": 587, "user": "api-user", "password": "y", "from": "digest@news.example.com",
           "name": "Digest", "reply_to": "vu@example.com", "copy": "owner@example.com"}

    def test_digest_uses_its_own_mailbox_when_it_is_set(self):
        """Свой ящик или сервис рассылок: письма дайджеста не идут с ящика радара и переписки."""
        (self.paths.config / gateway.OWN_MAIL).write_text(json.dumps(self.OWN))
        self.run_gateway("publish 7", PAGE)
        # Контрольная копия идет на адрес copy: у адреса отправителя в сервисе рассылок ящика может не быть.
        self.assertIn("контрольная копия отправлена на owner@example.com", self.run_gateway("test 7", letter()))
        self.clock = NOON + 60
        self.run_gateway("send 7", letter())
        self.request(1)
        self.run_gateway("outbox")
        (to_control, control), (_, anna), (_, boris), (to_report, report), (to_new, asked) = self.mail.sent
        self.assertEqual((to_control, to_report, to_new), ("owner@example.com", "owner@example.com", "new1@example.com"))
        for message in (control, anna, boris, report, asked):
            self.assertEqual(message["From"], "Digest <digest@news.example.com>")
            self.assertEqual(message["Reply-To"], "vu@example.com")
        # Письмо выпуска идет скрытой копией: в поле "Кому" отправитель, а не адрес контрольной копии.
        self.assertEqual((anna["To"], control["To"]), ("digest@news.example.com", "digest@news.example.com"))
        self.assertNotIn("owner@example.com", anna.as_string())
        # Все соединения открыты с настройками дайджеста, а не радара.
        self.assertEqual({settings["host"] for settings in self.mail.settings}, {"smtp.service.example"})

    def test_refused_control_copy_on_a_separate_address_pauses_the_mail_too(self):
        """Копия идет на отдельный адрес. Сервер его не принял: подписчикам письмо без копии не уйдет, почта ждет."""
        (self.paths.config / gateway.OWN_MAIL).write_text(json.dumps(self.OWN))
        self.run_gateway("publish 7", PAGE)
        self.mail.plan["owner@example.com"] = gateway.Refused(550, b"5.1.1 <owner@example.com> no such user")
        with self.assertRaisesRegex(gateway.NotSent, r"не принял адрес контрольной копии: 550 5\.1\.1$"):
            self.run_gateway("test 7", letter())
        with self.assertRaisesRegex(gateway.GatewayError, "почта на паузе"):
            self.run_gateway("test 7", letter())
        self.assertEqual((self.mail.opened, self.mail.sent), (1, []))
        self.assertFalse(self.paths.mark("7", "test").exists())

    def test_without_own_mailbox_letters_go_as_before(self):
        self.prepare()
        (to, control), = self.mail.sent
        self.assertEqual((to, control["From"], control["Reply-To"]), ("vu@example.com", "Виктория Уткина <vu@example.com>", None))
        self.assertEqual(self.mail.settings[0]["host"], "smtp.example.com")

    def test_broken_own_mailbox_never_falls_back_to_the_shared_one(self):
        own = self.paths.config / gateway.OWN_MAIL
        self.run_gateway("publish 7", PAGE)
        for content in ("{", json.dumps({**self.OWN, "password": ""}), json.dumps({**self.OWN, "copy": "не адрес"}),
                        json.dumps({**self.OWN, "contact": "не адрес"}), json.dumps({**self.OWN, "from": "digest"}), json.dumps([self.OWN])):
            own.write_text(content)
            with self.assertRaisesRegex(gateway.GatewayError, r"setup-digest\.sh --mail"):
                self.run_gateway("test 7", letter())
        self.request(1)
        with self.assertRaisesRegex(gateway.GatewayError, r"setup-digest\.sh --mail"):
            self.run_gateway("outbox")
        # Ни одного соединения: ящик радара шлюз вместо своего не берет. Заявка ждет, пока почту исправят.
        self.assertEqual((self.mail.opened, self.mail.sent, self.waiting()), (0, [], ["1.json"]))

    def test_mailcheck_tries_new_settings_without_sending_a_letter(self):
        answer = self.run_gateway("mailcheck", json.dumps(self.OWN).encode())
        self.assertEqual(answer, "почта работает: сервер smtp.service.example принял вход и адрес отправителя")
        # Шлюз вошел на сервер и спросил, примет ли он письмо от отправителя на адрес контрольной копии. Письма не было.
        self.assertEqual((self.mail.opened, self.mail.asked, self.mail.targets, self.mail.sent),
                         (1, ["digest@news.example.com"], ["owner@example.com"], []))
        self.assertEqual(self.mail.settings[0]["host"], "smtp.service.example")
        # Проверка ничего не записывает: ни настроек, ни паузы, ни строки в журнале.
        for trace in (self.paths.config / gateway.OWN_MAIL, self.paths.state / gateway.PAUSE, self.paths.state / "log"):
            self.assertFalse(trace.exists(), trace.name)

        # Сервер не принимает отправителя: в ответе только код, слов сервера и адресов нет, паузы нет.
        self.mail.own = (550, "550 5.7.1 sender digest@news.example.com is not verified")
        with self.assertRaisesRegex(gateway.GatewayError, r"не принимает письма от этого отправителя: 550 5\.7\.1$"):
            self.run_gateway("mailcheck", json.dumps(self.OWN).encode())
        self.assertFalse((self.paths.state / gateway.PAUSE).exists())
        for bad, why in ((b"{", "формате JSON"), (json.dumps({**self.OWN, "password": ""}).encode(), "нужны host, user, password и from"),
                         (json.dumps({**self.OWN, "reply_to": "кому-то"}).encode(), "reply_to - не адрес"),
                         (b" " * (gateway.MAX_SETTINGS + 1), "больше 16 КБ")):
            with self.assertRaisesRegex(gateway.GatewayError, why):
                self.run_gateway("mailcheck", bad)
        self.assertEqual(self.mail.opened, 2)

    def test_mailcheck_without_input_checks_the_working_mailbox_and_keeps_its_pause(self):
        self.assertIn("сервер smtp.example.com принял", self.run_gateway("mailcheck"))
        self.assertEqual((self.mail.asked, self.mail.targets), (["vu@example.com"], ["vu@example.com"]))
        # Действующий ящик на паузе после отказа: новая попытка продлила бы блокировку, шлюз ее не делает.
        gateway.set_pause(self.paths, self.clock, 3600, "проверка")
        with self.assertRaisesRegex(gateway.GatewayError, "почта на паузе"):
            self.run_gateway("mailcheck")
        self.assertEqual(self.mail.opened, 1)
        # Нового ящика пауза прежнего не касается.
        self.assertIn("почта работает", self.run_gateway("mailcheck", json.dumps(self.OWN).encode()))

    def test_bad_commands_and_pages_are_refused(self):
        for command in ("", "send", "send 0", "send 07", "send 7 8", "delete 7", "publish ../7", "outbox 7", "mailcheck 7"):
            with self.assertRaises(gateway.GatewayError):
                self.run_gateway(command, PAGE)
        with self.assertRaisesRegex(gateway.GatewayError, "нет оформления"):
            self.run_gateway("publish 7", b"<!doctype html><p>page</p>")
        with self.assertRaisesRegex(gateway.GatewayError, "сначала опубликуйте страницу"):
            self.run_gateway("test 7", letter())


CUT = object()  # сценарий сервера: оборвать соединение вместо ответа
ANSWERS = {"HELLO": "220 test ESMTP", "EHLO": "250-test\r\n250 AUTH PLAIN LOGIN", "AUTH": "235 2.7.0 ok", "MAIL": "250 2.1.0 ok",
           "RCPT": "250 2.1.5 ok", "DATA": "354 go ahead", "LETTER": "250 2.0.0 queued", "RSET": "250 2.0.0 ok", "QUIT": "221 2.0.0 bye"}


class Server(threading.Thread):
    """Почтовый сервер на одно соединение. script(команда, строка) дает ответ: None - обычный ответ, CUT - обрыв.
    HELLO - приветствие сервера, LETTER - ответ на переданное письмо. Что сказал клиент, копится в heard."""

    def __init__(self, sock: socket.socket, script, heard: list[str]):
        super().__init__(daemon=True)
        self.sock, self.script, self.heard = sock, script, heard

    def run(self) -> None:
        try:
            reader = self.sock.makefile("rb")
            verb, line = "HELLO", ""
            while True:
                reply = self.script(verb, line)
                if reply is CUT:
                    return
                reply = ANSWERS.get(verb, "502 5.5.2 unknown command") if reply is None else reply
                self.sock.sendall((reply + "\r\n").encode())
                if verb == "QUIT":
                    return
                if verb == "DATA" and reply.startswith("354"):
                    while reader.readline() not in (b".\r\n", b""):
                        pass
                    verb, line = "LETTER", ""
                    self.heard.append("LETTER")
                    continue
                raw = reader.readline()
                if not raw:
                    return
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                verb = line.split(" ", 1)[0].upper()
                self.heard.append("AUTH" if verb == "AUTH" else line.lower())
        except OSError:
            pass
        finally:
            self.sock.close()


class Pair(smtplib.SMTP):
    """smtplib без сети: вместо почтового сервера - сценарий на другом конце пары сокетов."""

    script = staticmethod(lambda verb, line: None)
    heard: list[str] = []

    def __init__(self, host, port, context=None, timeout=60):
        super().__init__(host, port, local_hostname="gateway.test", timeout=5)

    def _get_socket(self, host, port, timeout):
        mine, theirs = socket.socketpair()
        mine.settimeout(5)
        Server(theirs, type(self).script, type(self).heard).start()
        return mine


class ConnectionTest(unittest.TestCase):
    """Класс Smtp и настоящий разговор smtplib с почтовым сервером: что шлюз говорит серверу и как понимает ответы."""

    MAIL = {"host": "smtp.example.com", "port": 465, "user": "vu@example.com", "password": "x", "from": "vu@example.com", "name": "Виктория Уткина"}

    def setUp(self):
        self.addCleanup(setattr, smtplib, "SMTP_SSL", smtplib.SMTP_SSL)
        smtplib.SMTP_SSL = Pair
        self.addCleanup(setattr, gateway, "BETWEEN", gateway.BETWEEN)
        gateway.BETWEEN = 0
        self.heard: list[str] = []
        Pair.heard = self.heard
        self.server(lambda verb, line: None)

    def server(self, script) -> None:
        Pair.script = staticmethod(script)

    def letter(self, to: str = "new@example.com"):
        return gateway.confirmation(self.MAIL, to, "N" * 24), to

    def test_letter_and_question_about_the_mailbox_as_the_server_hears_them(self):
        smtp = gateway.Smtp(self.MAIL)
        smtp.send(*self.letter())
        # Вопрос о ящике отправителя: письмо начато и отменено, само письмо не передается.
        self.assertEqual(smtp.probe("vu@example.com"), (250, "250 2.1.5 ok"))
        smtp.close()
        self.assertEqual(self.heard, ["ehlo gateway.test", "AUTH", "mail from:<vu@example.com>", "rcpt to:<new@example.com>", "data", "LETTER",
                                      "mail from:<vu@example.com>", "rcpt to:<vu@example.com>", "rset", "quit"])

    def test_refusals_of_the_server_are_told_apart_by_the_step(self):
        words = "<new@example.com> user new in domain example.com"
        cases = (("RCPT", f"550 5.1.1 {words}", gateway.Refused, None),
                 ("RCPT", f"421 4.7.0 {words}", gateway.Refused, None),
                 ("MAIL", f"451 4.7.1 {words}", gateway.SenderRefused, gateway.PAUSE_TEMPORARY),
                 ("MAIL", f"550 5.7.1 {words}", gateway.SenderRefused, gateway.PAUSE_REFUSED),
                 ("DATA", f"554 5.7.1 {words}", gateway.NotSent, gateway.PAUSE_REFUSED),
                 ("LETTER", f"554 5.7.1 {words}", gateway.NotSent, gateway.PAUSE_REFUSED),
                 ("LETTER", f"451 4.7.1 {words}", gateway.NotSent, gateway.PAUSE_TEMPORARY),
                 # Обрыв до команды DATA: письмо точно не ушло. С нее начиная - неизвестно.
                 ("MAIL", CUT, gateway.Broken, gateway.PAUSE_NETWORK),
                 ("RCPT", CUT, gateway.Broken, gateway.PAUSE_NETWORK),
                 ("DATA", CUT, gateway.Unclear, None),
                 ("LETTER", CUT, gateway.Unclear, None))
        for step, reply, kind, pause in cases:
            with self.subTest(step=step, reply=reply if reply is CUT else reply[:3]):
                self.server(lambda verb, line: reply if verb == step else None)
                smtp = gateway.Smtp(self.MAIL)
                with self.assertRaises(kind) as failed:
                    smtp.send(*self.letter())
                smtp.close()
                self.assertIs(type(failed.exception), kind)
                if kind is gateway.Refused:
                    # Ответ об адресе идет в журнал шлюза целиком: там он хранится 30 дней.
                    self.assertEqual((failed.exception.code, failed.exception.reply), (int(reply[:3]), reply))
                    continue
                # В тексте для ответа шлюза - только код. Слова сервера лежат отдельно, для журнала шлюза.
                for mark in ("new@", "example.com", "user new"):
                    self.assertNotIn(mark, str(failed.exception))
                if reply is not CUT:
                    self.assertIn(reply[:9], str(failed.exception))
                    self.assertEqual(failed.exception.reply, reply)
                if pause:
                    self.assertEqual(failed.exception.pause, pause)

    def test_question_about_the_mailbox_gives_the_code_of_the_server(self):
        for step, reply, expected in (("RCPT", "550 5.7.1 <vu@example.com> sending limit exceeded", 550), ("MAIL", "451 4.7.1 try again later", 451),
                                      ("RCPT", "251 2.1.5 will forward", 251)):
            with self.subTest(reply=reply):
                self.heard.clear()
                self.server(lambda verb, line: reply if verb == step else None)
                smtp = gateway.Smtp(self.MAIL)
                self.assertEqual(smtp.probe("vu@example.com"), (expected, reply))
                smtp.close()
                self.assertNotIn("data", self.heard)
        # Ответ о ящике уже получен: обрыв на отмене начатого письма его не меняет.
        self.server(lambda verb, line: CUT if verb == "RSET" else None)
        smtp = gateway.Smtp(self.MAIL)
        self.assertEqual(smtp.probe("vu@example.com")[0], 250)
        smtp.close()
        # Обрыв до ответа: спросить не удалось.
        self.server(lambda verb, line: CUT if verb == "MAIL" else None)
        smtp = gateway.Smtp(self.MAIL)
        with self.assertRaises(gateway.Broken):
            smtp.probe("vu@example.com")
        smtp.close()

    def test_only_a_refused_password_pauses_the_mail_for_a_day(self):
        cases = (("AUTH", "535 5.7.8 Error: authentication failed for vu@example.com", gateway.PAUSE_REFUSED, "не принял логин или пароль приложения: 535 5.7.8"),
                 ("AUTH", "454 4.7.0 Temporary authentication failure", gateway.PAUSE_TEMPORARY, "временно не пускает в ящик: 454 4.7.0"),
                 ("AUTH", CUT, gateway.PAUSE_NETWORK, "вход на почтовый сервер оборвался"),
                 ("EHLO", "421 4.7.0 Too many connections", gateway.PAUSE_NETWORK, "вход на почтовый сервер оборвался"),
                 ("HELLO", "421 4.7.0 Try again later", gateway.PAUSE_NETWORK, "не удалось подключиться к почтовому серверу"),
                 ("HELLO", CUT, gateway.PAUSE_NETWORK, "не удалось подключиться к почтовому серверу"))
        for step, reply, pause, words in cases:
            with self.subTest(step=step, reply=reply if reply is CUT else reply[:3]):
                self.server(lambda verb, line: reply if verb == step else None)
                with self.assertRaises(gateway.NotSent) as failed:
                    gateway.Smtp(self.MAIL)
                self.assertEqual(failed.exception.pause, pause)
                self.assertIn(words, str(failed.exception))
                self.assertNotIn("@", str(failed.exception))

    def test_refused_request_is_judged_on_a_second_connection(self):
        """Вся цепочка без подмен: очередь, настоящий класс Smtp, два соединения с сервером."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        paths = gateway.Paths(config=tmp / "etc", state=tmp / "state", pages=tmp / "www", site=tmp / "site")
        for folder in (paths.config, paths.state, paths.pages, paths.site / "outbox"):
            folder.mkdir(parents=True)
        (paths.config / "mail.json").write_text(json.dumps(self.MAIL))
        now = NOON - 3600
        for n, address in enumerate(("gone@example.com", "new@example.com"), 1):
            item = paths.site / "outbox" / f"{n}.json"
            item.write_text(json.dumps({"to": address, "key": "N" * 24}))
            os.utime(item, (now, now))
        self.server(lambda verb, line: "550 5.1.1 no such user" if verb == "RCPT" and "gone@" in line else None)
        answer = gateway.run("outbox", io.BytesIO(b""), paths, now=lambda: now)
        self.assertEqual(answer, "письма со ссылкой подтверждения: отправлено 0, отброшено 1, ждут своей очереди: 1")
        # Первое соединение закрыто до второго. На втором - только вопрос о ящике отправителя, без письма.
        self.assertEqual(self.heard, ["ehlo gateway.test", "AUTH", "mail from:<vu@example.com>", "rcpt to:<gone@example.com>", "rset", "quit",
                                      "ehlo gateway.test", "AUTH", "mail from:<vu@example.com>", "rcpt to:<vu@example.com>", "rset", "quit"])
        self.heard.clear()
        answer = gateway.run("outbox", io.BytesIO(b""), paths, now=lambda: now + 60)
        self.assertEqual(answer, "письма со ссылкой подтверждения: отправлено 1, отброшено 0")
        self.assertEqual(self.heard, ["ehlo gateway.test", "AUTH", "mail from:<vu@example.com>", "rcpt to:<new@example.com>", "data", "LETTER", "quit"])
        self.assertFalse((paths.state / gateway.PAUSE).exists() or (paths.state / gateway.CONFIRM_PAUSE).exists())


if __name__ == "__main__":
    unittest.main()

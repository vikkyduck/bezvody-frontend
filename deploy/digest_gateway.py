#!/usr/bin/python3 -I
"""Шлюз рассылки "ЖЖ ИИ" на сервере nowater.tech (до 01.01.2027 - "Дайджест ИИ"): публикует страницу выпуска, отправляет письмо
подписчикам, письма со ссылкой подтверждения подписки и приветственные письма после подтверждения.

Работает от пользователя radar, ставится deploy/setup-digest.sh в /usr/local/sbin/nowater-digest.
Запускают его три таймера на сервере: наблюдатель выпуска (deploy/digest_watch.py), разбор очереди
подтверждений и проверка сроков хранения. Команда приходит в SSH_ORIGINAL_COMMAND или словами запуска,
данные - потоком ввода:

  publish N  < page.html   страница на https://nowater.tech/digest/N
  test N     < mail.json   контрольная копия письма только на ящик отправителя
  send N     < mail.json   письмо подписчикам, каждому один раз
  status N                 что уже сделано
  outbox                   письма из очереди сайта: со ссылкой подтверждения и приветственные
  tidy                     только сроки хранения, к почтовому серверу не обращается
  mailcheck  < mail.json   проверка настроек почты без письма, пустой ввод - проверка действующих

N - номер выпуска. Подписчиков шлюз читает из файла сайта (src/lib/server-digest-store.ts) и сам его не
меняет. В этом файле только адреса, которые человек сам подтвердил по ссылке из письма: решение Виктории
от 01.01.2027. Заявки без подтверждения сайт держит в другом файле, шлюзу он закрыт.

Почта. У дайджеста может быть свой ящик или сервис рассылок: /etc/nowater-radar/digest-mail.json, его
записывает deploy/setup-digest.sh --mail. Пока этого файла нет, письма идут с ящика AI-радара:
/etc/nowater-radar/mail.json. Если свой файл есть, но не читается, письма не уходят: на общий ящик шлюз
сам не возвращается.

Согласования выпуска нет: это решение Виктории. Вместо него работают четыре правила:
  - подписчикам уходит только то письмо, которое уже ушло Виктории контрольной копией;
  - письмо уходит не раньше времени send_at из mail.json и не раньше чем через 30 минут после
    контрольной копии: за это время выпуск можно остановить (digest/README.md);
  - письмо уходит каждому адресу один раз. Если разговор с почтовым сервером оборвался и неясно,
    ушло ли письмо, этому адресу оно второй раз не отправляется;
  - выпуск старше 3 суток не отправляется.

Каждый подписчик получает свое письмо скрытой копией: в поле "Кому" стоит адрес отправителя, как у
AI-радара (решение Виктории от 22.12.2026). Письма отличаются одной ссылкой - личной ссылкой отписки.
Ссылка отписки стоит в подвале каждого письма: письма выпуска, письма со ссылкой подтверждения и
приветственного.

Приветственное письмо уходит один раз, после подтверждения подписки. Его слова - Виктории, от 01.01.2027.
Сайт кладет заявку на него в ту же очередь, что и заявку на письмо подтверждения, файлом с окончанием
.welcome. Шлюз отправляет такое письмо только адресу из базы подтвердивших. Личный ящик автора, который
назван в письме, лежит в настройках почты на сервере (contact), в репозитории его нет.

Ящик отправителя шлюз бережет: в сутки не больше ISSUE_PER_DAY писем подписчикам, выпуска и приветственных
вместе, и CONFIRM_PER_DAY писем подтверждения. Пока своего ящика у дайджеста нет, он один на радар, дайджест и переписку. После отказа
почтового сервера шлюз не обращается к почте до конца паузы: каждая новая попытка продлевает блокировку
ящика на сутки.

Очередь подтверждений наполняют посетители сайта, поэтому сбой на заявке с формы сам по себе не
останавливает выпуск. Если почтовый сервер не принял адрес из заявки или оборвал на ней разговор, шлюз
на новом соединении спрашивает, примет ли сервер письмо на ящик отправителя. Примет - дело в заявке:
она удаляется или ждет второй попытки, остальные идут дальше. Не примет - ограничен сам ящик, и ждет
вся почта шлюза. Спросить не удалось - шлюз о ящике не судит: ждет только очередь. Если сервер не
принял уже переданное письмо подтверждения, тоже ждет только очередь: у нее своя пауза.

В ответах шлюза нет ни адресов подписчиков, ни слов почтового сервера, только код его ответа: сервер
может назвать получателя, а ответы шлюза попадают в журнал наблюдателя. Адрес, который не принял
почтовый сервер, и слова сервера остаются в журнале шлюза на сервере на 30 дней.
Сроки не зависят от того, идут ли письма: уборку делает каждый запуск шлюза, кроме status. Раз в час
его запускает отдельный таймер с командой tidy. Этот таймер работает и тогда, когда рассылка остановлена.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import html
import json
import math
import os
import re
import smtplib
import ssl
import sys
import time
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Any, BinaryIO, Callable

NUMBER = re.compile(r"[1-9]\d{0,3}")
# Адрес только латиницей и строчными: до знака @ буквы, цифры и знаки _ % + -, точка стоит только между ними.
# Домен - метки из букв, цифр и дефиса. То же правило у сайта (src/lib/digest.ts, тест в tests/digest.test.ts).
# Адрес с другими буквами требует от почтового сервера особой поддержки. Без нее отправка обрывается до
# разговора с сервером, и шлюз принимал это за сбой связи: одна заявка с формы ставила почту на паузу.
EMAIL = re.compile(r"[a-z0-9_%+-]+(?:\.[a-z0-9_%+-]+)*@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,24}|xn--[a-z0-9-]{2,59})")
KEY = re.compile(r"[A-Za-z0-9_-]{20,64}")
SITE = "https://nowater.tech"
URL = SITE + "/digest/{}"
UNSUBSCRIBE = SITE + "/digest/otpiska"
CONFIRM = SITE + "/digest/podtverzhdenie"
MSK = dt.timezone(dt.timedelta(hours=3))
MAX_PAGE = 8 * 1024 * 1024
MAX_MAIL = 2 * 1024 * 1024
MAX_SETTINGS = 16 * 1024
OWN_MAIL = "digest-mail.json"  # свой ящик или сервис рассылок дайджеста: deploy/setup-digest.sh --mail

ISSUE_PER_DAY = 200           # писем подписчикам в сутки, выпуска и приветственных вместе: лимит ящика Яндекса через SMTP - 300 получателей
CONFIRM_PER_DAY = 40          # писем со ссылкой подтверждения в сутки
WELCOME_PER_DAY = 40          # приветственных писем в сутки. Они идут в счет ISSUE_PER_DAY: предел ящика от них не растет
WELCOME = ".welcome"          # окончание файла приветственного письма в очереди сайта. У письма подтверждения - .json
SAMPLE_ISSUE = 0              # номер выпуска для ссылки "Пример выпуска" в приветственном письме, тот же, что SAMPLE_ISSUE в src/lib/digest.ts. 0 - ссылки нет
TASK_FORM = ""                # адрес формы, в которую читатель записывает рабочую задачу для ИИ. Пока адреса нет, абзаца о форме в приветственном письме нет
HOLD = 30 * 60                # секунд от контрольной копии до отправки подписчикам
FRESH = 3 * 24 * 3600         # секунд после send_at, пока выпуск еще отправляется
PAUSE_NETWORK = 15 * 60       # пауза, если почтовый сервер не ответил
PAUSE_TEMPORARY = 60 * 60     # пауза после временного отказа
PAUSE_REFUSED = 24 * 3600 + 600  # пауза после отказа: блокировка ящика длится сутки от последней попытки
OUTBOX_MAX_AGE = 2 * 24 * 3600
LOG_DAYS = 30                 # дней хранится строка журнала: в нем бывают адреса, которые не принял почтовый сервер
BETWEEN = 1.0                 # секунд между письмами одной пачки
STREAK = 3                    # отказов подписчикам подряд, после которых шлюз видит ограничение рассылки и ждет
PAUSE = "pause"               # пауза всей почты шлюза: сбой связи, отказ в логине, отказ принять письмо выпуска
CONFIRM_PAUSE = "outbox-pause"  # пауза только писем подтверждения: сервер не принял письмо из очереди сайта
STAMP = "%Y-%m-%dT%H:%M:%S+03:00"
REPLY_CODE = re.compile(r"\s*(\d{3})(?:[ -]+(\d\.\d{1,3}\.\d{1,3})(?!\d))?")
SPOILED = (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError)  # запись на диске испорчена


class GatewayError(Exception):
    """Команда не выполнена. Текст понятен человеку."""


class NotSent(GatewayError):
    """Письмо точно не ушло. pause - на сколько секунд шлюз перестает обращаться к почте.
    reply - слова почтового сервера целиком: они идут только в журнал шлюза."""

    def __init__(self, text: str, pause: int = 0, reply: str = ""):
        super().__init__(text)
        self.pause = pause
        self.reply = reply


class SenderRefused(NotSent):
    """Почтовый сервер не принял ящик отправителя еще до того, как узнал получателя."""


class Broken(NotSent):
    """Разговор с почтовым сервером оборвался до передачи письма: оно точно не ушло."""


class Unclear(GatewayError):
    """Письмо передавалось, и неизвестно, принял ли его почтовый сервер."""

    def __init__(self, text: str, reply: str = ""):
        super().__init__(text)
        self.reply = reply


class Refused(Exception):
    """Почтовый сервер не принял адрес получателя."""

    def __init__(self, code: int, text: bytes | str):
        self.code = code
        self.reply = f"{code} {text.decode('utf-8', 'replace') if isinstance(text, bytes) else text}".strip()
        super().__init__(self.reply)


class Held(GatewayError):
    """Письмо подтверждения не ушло, и о ящике отправителя это ничего не говорит. pause - на сколько секунд
    ждет очередь подтверждений. Выпуск такая остановка не задерживает."""

    def __init__(self, text: str, pause: int, reply: str = ""):
        super().__init__(text)
        self.pause = pause
        self.reply = reply


@dataclass(frozen=True)
class Paths:
    config: Path = Path("/etc/nowater-radar")
    state: Path = Path("/var/lib/nowater-digest/state")
    pages: Path = Path("/var/www/nowater-reports/digest")
    site: Path = Path("/var/lib/nowater-digest/site")

    def page(self, number: str) -> Path:
        return self.pages / f"{number}.html"

    def mark(self, number: str, kind: str) -> Path:
        return self.state / f"{number}.{kind}"


def code_of(reply: object) -> str:
    """Код ответа почтового сервера без его слов. В словах сервер может назвать получателя, а ответы шлюза
    попадают в журнал наблюдателя, который не чистится. Слова сервера целиком пишутся только в журнал шлюза."""
    found = REPLY_CODE.match(str(reply))
    return " ".join(part for part in found.groups() if part) if found else "без кода"


def _said(reply: object) -> str:
    return reply.decode("utf-8", "replace") if isinstance(reply, bytes) else str(reply)


class Smtp:
    """Одно соединение с почтовым сервером на всю пачку писем."""

    def __init__(self, settings: dict):
        host, port = settings["host"], int(settings.get("port", 465))
        context = ssl.create_default_context()
        try:
            if port == 465:
                self.server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, context=context, timeout=60)
            else:
                self.server = smtplib.SMTP(host, port, timeout=60)
                self.server.starttls(context=context)
        except (smtplib.SMTPException, OSError) as error:
            raise NotSent(f"не удалось подключиться к почтовому серверу {host}:{port}: {type(error).__name__}", PAUSE_NETWORK, str(error)) from error
        try:
            self.server.login(settings["user"], settings["password"])
        except smtplib.SMTPAuthenticationError as error:
            self.close()
            reply = f"{error.smtp_code} {_said(error.smtp_error)}"
            if 400 <= error.smtp_code < 500:  # сервер просит зайти позже: это не отказ принять пароль
                raise NotSent(f"почтовый сервер временно не пускает в ящик: {code_of(reply)}", PAUSE_TEMPORARY, reply) from error
            raise NotSent(f"почтовый сервер не принял логин или пароль приложения: {code_of(reply)}", PAUSE_REFUSED, reply) from error
        except (smtplib.SMTPException, OSError) as error:
            self.close()
            raise NotSent(f"вход на почтовый сервер оборвался: {type(error).__name__}", PAUSE_NETWORK, str(error)) from error

    def send(self, message: EmailMessage, to: str) -> None:
        # До команды DATA письмо серверу не передается: сбой раньше нее точно значит, что письмо не ушло.
        began: list[bool] = []
        data = self.server.data

        def staged(*args: Any, **kwargs: Any) -> Any:
            began.append(True)
            return data(*args, **kwargs)

        self.server.data = staged  # type: ignore[method-assign]
        try:
            self.server.send_message(message, to_addrs=[to])
        except smtplib.SMTPRecipientsRefused as error:
            raise Refused(*error.recipients.get(to, (0, b""))) from error
        except smtplib.SMTPSenderRefused as error:
            reply = f"{error.smtp_code} {_said(error.smtp_error)}"
            pause = PAUSE_TEMPORARY if 400 <= error.smtp_code < 500 else PAUSE_REFUSED
            raise SenderRefused(f"почтовый сервер не принял ящик отправителя: {code_of(reply)}", pause, reply) from error
        except smtplib.SMTPDataError as error:
            reply = f"{error.smtp_code} {_said(error.smtp_error)}"
            pause = PAUSE_TEMPORARY if 400 <= error.smtp_code < 500 else PAUSE_REFUSED
            raise NotSent(f"почтовый сервер отказался принять письмо: {code_of(reply)}", pause, reply) from error
        except (smtplib.SMTPException, OSError) as error:
            if not began:
                raise Broken(f"почтовый сервер оборвал разговор до передачи письма: {type(error).__name__}", PAUSE_NETWORK, str(error)) from error
            raise Unclear(f"письмо передавалось, но почтовый сервер оборвал разговор: {type(error).__name__}", str(error)) from error
        finally:
            del self.server.data

    def probe(self, address: str, to: str = "") -> tuple[int, str]:
        """Примет ли почтовый сервер письмо с ящика отправителя на него же. Шлюз начинает письмо и отменяет
        его: MAIL FROM, RCPT TO, RSET. Само письмо не передается. Возвращает код и ответ сервера целиком.
        to - адрес контрольной копии, если она идет не на ящик отправителя."""
        try:
            self.server.ehlo_or_helo_if_needed()
            code, reply = self.server.mail(address)
            if code == 250:
                code, reply = self.server.rcpt(to or address)
        except (smtplib.SMTPException, OSError) as error:
            raise Broken(f"не удалось спросить почтовый сервер о ящике отправителя: {type(error).__name__}", PAUSE_NETWORK, str(error)) from error
        try:
            self.server.rset()
        except (smtplib.SMTPException, OSError):
            pass  # ответ о ящике уже получен, отмена начатого письма на него не влияет
        return code, f"{code} {_said(reply)}".strip()

    def close(self) -> None:
        try:
            self.server.quit()
        except (smtplib.SMTPException, OSError):
            pass


Mailer = Callable[[dict], Any]


def read_limited(stream: BinaryIO, limit: int, what: str) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise GatewayError(f"{what} больше {limit // (1024 * 1024)} МБ")
    if not data:
        raise GatewayError(f"{what}: пустой ввод")
    return data


def write_atomic(target: Path, data: bytes, mode: int) -> None:
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    with open(temporary, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(temporary, mode)
    os.replace(temporary, target)


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def moscow(moment: float, pattern: str = "%d.%m.%Y %H:%M") -> str:
    return dt.datetime.fromtimestamp(moment, MSK).strftime(pattern)


def _logged_at(line: str) -> str:
    try:
        return str(json.loads(line).get("at", ""))
    except SPOILED:
        return ""


def _fresh_lines(paths: Paths, now: float) -> tuple[list[str], int]:
    """Строки журнала не старше LOG_DAYS дней и число строк, у которых срок вышел."""
    try:
        lines = (paths.state / "log").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    edge = moscow(now - LOG_DAYS * 24 * 3600, STAMP)
    kept = [line for line in lines if _logged_at(line) >= edge]
    return kept, len(lines) - len(kept)


def _write_log(paths: Paths, lines: list[str]) -> None:
    write_atomic(paths.state / "log", ("\n".join(lines) + "\n" if lines else "").encode("utf-8"), 0o600)


def log(paths: Paths, now: float, **entry: object) -> None:
    """Строка в журнал шлюза. Строки старше LOG_DAYS дней уходят: адрес подписчика не лежит в журнале дольше."""
    kept, _ = _fresh_lines(paths, now)
    kept.append(json.dumps({"at": moscow(now, STAMP), **entry}, ensure_ascii=False))
    _write_log(paths, kept)


def _first_record(started: Path) -> float:
    """Когда началась отправка выпуска: время первой строки учета. Время стоит в самой строке: шлюз считает
    по своим часам. Если времени нет ни в одной строке, берется время файла. Файл не прочитался - учет
    считается свежим, и его не трогают."""
    try:
        lines = started.read_bytes().decode("utf-8", "replace").splitlines()
    except OSError:
        return float("inf")
    for line in lines:
        try:
            at = float(json.loads(line)["t"])
        except SPOILED:
            continue
        if math.isfinite(at):
            return at
    try:
        return started.stat().st_mtime
    except OSError:
        return float("inf")


def tidy(paths: Paths, now: float) -> None:
    """Сроки хранения адресов. Работает при каждом запуске шлюза, поэтому не зависит от того, идут ли письма.

    Журнал: строки старше LOG_DAYS дней уходят. Пауза, которая кончилась: ее запись с причиной удаляется.
    Учет отправки выпуска, начатой больше FRESH секунд назад: отправка начинается не раньше назначенного
    времени, поэтому такой выпуск уже устарел и не отправится, адреса в учете больше не нужны. От него
    остается отметка с числами, как после обычной отправки, и выпуск закрыт для повторной отправки."""
    # Обрыв записи оставляет временный файл: это может быть копия журнала с адресами. Такие файлы пишет
    # только шлюз, а уборка идет под его замком: другой записи в это время нет, любой такой файл - остаток сбоя.
    for stray in paths.state.glob(".*.tmp"):
        try:
            stray.unlink()
        except OSError:
            pass
    kept, expired = _fresh_lines(paths, now)
    if expired:
        _write_log(paths, kept)
    for name in (PAUSE, CONFIRM_PAUSE):
        if (paths.state / name).exists() and not pause_left(paths, now, name):
            (paths.state / name).unlink(missing_ok=True)
    for started in sorted(paths.state.glob("*.ledger")):
        number = started.name[:-len(".ledger")]
        if not NUMBER.fullmatch(number):
            continue
        if paths.mark(number, "sent").exists():
            started.unlink(missing_ok=True)  # выпуск отправлен, учет остался после сбоя между двумя записями
            continue
        if now - _first_record(started) <= FRESH:
            continue
        state = ledger(paths, number, damaged_ok=True)
        counts = {"sent": 0, "refused": 0, "unknown": 0}
        for status in state.values():
            if status in DONE:
                counts["unknown" if status == "sending" else status] += 1
        # Сначала отметка, потом удаление учета: после обрыва между ними выпуск уже закрыт.
        write_atomic(paths.mark(number, "sent"), json.dumps({"at": now, "stale": True, **counts}).encode(), 0o600)
        started.unlink(missing_ok=True)
        log(paths, now, action="closed", number=number, **counts)


def address_ok(address: str) -> bool:
    """Адрес годится для письма: правило EMAIL и длины из RFC 5321. Адрес уже приведен к строчным буквам."""
    return len(address) <= 254 and len(address.partition("@")[0]) <= 64 and bool(EMAIL.fullmatch(address))


def checked(mail: object, hint: str) -> dict:
    """Настройки почты годятся для работы: есть сервер, вход и адрес отправителя. Три адреса необязательны:
    reply_to - кому отвечают подписчики, copy - куда идут контрольная копия и итог отправки, contact - личный
    ящик автора, который называет приветственное письмо."""
    if not isinstance(mail, dict) or not all(isinstance(mail.get(key), str) and mail[key].strip() for key in ("host", "user", "password", "from")):
        raise GatewayError(f"настройки почты не прочитались, {hint}")
    if "@" not in mail["from"]:
        raise GatewayError(f"в настройках почты from - не адрес почты, {hint}")
    for key in ("reply_to", "copy", "contact"):
        value = mail.get(key)
        if value and not (isinstance(value, str) and address_ok(value)):
            raise GatewayError(f"в настройках почты {key} - не адрес почты, {hint}")
    return mail


def settings(paths: Paths) -> dict:
    """Почта дайджеста. Свой ящик или сервис рассылок записан в digest-mail.json. Если файл есть, но не
    читается, письма не уходят: на общий ящик шлюз сам не возвращается. Пока файла нет, работает ящик AI-радара."""
    own = paths.config / OWN_MAIL
    try:
        separate = own.exists() or own.is_symlink()
    except OSError:
        separate = True  # файл не разглядеть: считаем, что он есть
    if separate:
        return checked(read_json(own), "запустите deploy/setup-digest.sh --mail")
    return checked(read_json(paths.config / "mail.json"), "запустите deploy/setup-radar.sh")


def owner(mail: dict) -> str:
    """Куда идут контрольная копия и итог отправки: адрес copy из настроек, без него - ящик отправителя.
    У сервиса рассылок адрес отправителя может быть без ящика: писать на него нельзя."""
    return str(mail.get("copy") or mail["from"])


def subscribers(paths: Paths) -> list[tuple[str, str]]:
    """Подтвержденные подписчики: адрес и личный ключ отписки. Первыми идут те, кто подписался раньше."""
    source = paths.site / "subscribers.json"
    if not source.exists():
        return []
    try:
        items = json.loads(source.read_text(encoding="utf-8"))["items"]
        confirmed = sorted((item for item in items if item.get("status") == "confirmed"), key=lambda item: str(item.get("confirmedAt", "")))
    except (OSError, *SPOILED) as error:
        raise GatewayError("список подписчиков не прочитался: файл сайта поврежден или закрыт для шлюза") from error
    people, seen = [], set()
    for item in confirmed:
        address, key = str(item.get("email", "")).strip().lower(), str(item.get("key", ""))
        if address_ok(address) and KEY.fullmatch(key) and address not in seen:
            seen.add(address)
            people.append((address, key))
    return people


# ---------- пауза и суточный счет ----------

def pause_left(paths: Paths, now: float, name: str = PAUSE) -> str:
    """Пусто, если к почте можно обращаться. Иначе - до какого времени пауза и почему.

    Пауз две. PAUSE останавливает всю почту шлюза. CONFIRM_PAUSE останавливает только письма подтверждения."""
    pause = read_json(paths.state / name)
    try:
        until = float(pause.get("until", 0))
    except SPOILED:
        until = 0.0
    if not until > now:  # так же отвечает запись с нечисловым временем
        return ""
    what = "почта" if name == PAUSE else "письма подтверждения"
    return f"{what} на паузе до {moscow(min(until, now + 3650 * 24 * 3600))} по Москве: {pause.get('why', '')}"


def set_pause(paths: Paths, now: float, seconds: int, why: str, name: str = PAUSE, reply: str = "") -> None:
    """why видно в ответах шлюза, поэтому в нем только код ответа сервера. reply - слова сервера для журнала шлюза."""
    if seconds > 0:
        write_atomic(paths.state / name, json.dumps({"until": now + seconds, "why": why}, ensure_ascii=False).encode(), 0o600)
        log(paths, now, action="pause", scope=name, seconds=seconds, why=why, reply=reply)


def deferred(paths: Paths) -> dict[str, dict]:
    """Заявки из очереди подтверждений, на которых шлюз уже останавливался. По имени файла заявки: at - время,
    раньше которого шлюз к ней не возвращается, why - какие остановки были: address - сервер временно не
    принял адрес, broken - разговор оборвался до передачи письма, letter - сервер не принял само письмо.
    Вторая остановка того же рода заявку удаляет. Адресов здесь нет."""
    later = read_json(paths.state / "outbox-refused").get("later")
    known: dict[str, dict] = {}
    for name, mark in later.items() if isinstance(later, dict) else ():
        try:
            at, why = float(mark["at"]), [str(kind) for kind in mark["why"]]
        except SPOILED:
            continue
        known[str(name)] = {"at": at if math.isfinite(at) else 0.0, "why": why}
    return known


def set_deferred(paths: Paths, later: dict[str, dict]) -> None:
    target = paths.state / "outbox-refused"
    if later:
        write_atomic(target, json.dumps({"later": later}).encode(), 0o600)
    else:
        target.unlink(missing_ok=True)


def _day(paths: Paths, now: float) -> Path:
    return paths.state / f"day-{moscow(now, '%Y-%m-%d')}.json"


def spent(paths: Paths, now: float, kind: str) -> int:
    return int(read_json(_day(paths, now)).get(kind, 0))


def spend(paths: Paths, now: float, kind: str) -> None:
    counts = read_json(_day(paths, now))
    counts[kind] = int(counts.get(kind, 0)) + 1
    write_atomic(_day(paths, now), json.dumps(counts).encode(), 0o600)
    for old in sorted(paths.state.glob("day-*.json"))[:-7]:
        old.unlink()


# ---------- письма ----------

def letter(raw: bytes, number: str) -> tuple[dict, str, float]:
    """Письмо выпуска из digest/render.py: проверенное, с отпечатком и временем отправки."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise GatewayError("письмо должно быть файлом mail.json из digest/render.py") from error
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data[k].strip() for k in ("subject", "html", "text", "send_at")):
        raise GatewayError("в mail.json нужны тема, html, text и время отправки send_at")
    if "\n" in data["subject"] or "\r" in data["subject"] or len(data["subject"]) > 200:
        raise GatewayError("тема письма должна быть одной строкой до 200 знаков")
    url = URL.format(number)
    if data.get("number") != int(number) or url not in data["text"] or url not in data["html"]:
        raise GatewayError(f"письмо собрано не для выпуска {number}: в нем нет ссылки {url}")
    if UNSUBSCRIBE not in data["text"] or UNSUBSCRIBE not in data["html"] or UNSUBSCRIBE + "?" in data["text"] + data["html"]:
        raise GatewayError(f"в письме нужна ссылка отписки {UNSUBSCRIBE} без дополнений: личный ключ шлюз добавляет сам")
    try:
        send_at = dt.datetime.fromisoformat(data["send_at"])
        if send_at.tzinfo is None:
            raise ValueError
    except ValueError as error:
        raise GatewayError("время отправки send_at нужно в виде 2027-01-09T12:00:00+03:00") from error
    canonical = json.dumps({k: data[k] for k in ("subject", "html", "text", "send_at")}, ensure_ascii=False, sort_keys=True)
    return data, hashlib.sha256(canonical.encode("utf-8")).hexdigest(), send_at.timestamp()


def message(mail: dict, subject: str, text: str, page: str = "", *, to: str = "", unsubscribe: str = "", bulk: bool = True) -> EmailMessage:
    """Письмо выпуска идет скрытой копией: в поле "Кому" стоит отправитель, адрес подписчика шлюз
    называет почтовому серверу отдельно. Приветственное письмо адресовано самому человеку: оно не
    рассылка (bulk=False), но кнопку отписки почтовой программе тоже дает. Письмо подтверждения идет
    без unsubscribe: заголовков отписки у него нет, почему - в confirmation."""
    msg = EmailMessage()
    msg["From"] = formataddr((mail.get("name") or "", mail["from"]))
    msg["To"] = to or mail["from"]
    if mail.get("reply_to"):
        msg["Reply-To"] = mail["reply_to"]
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=mail["from"].rsplit("@", 1)[1])
    if unsubscribe:
        # Почтовые службы показывают по этим заголовкам свою кнопку отписки: она отписывает без перехода на сайт.
        msg["List-Unsubscribe"] = f"<{unsubscribe}>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        if bulk:
            msg["List-Id"] = "<digest.nowater.tech>"
            msg["Precedence"] = "bulk"
    msg.set_content(text)
    if page:
        msg.add_alternative(page, subtype="html")
    return msg


CONFIRM_SUBJECT = "Подтвердите подписку на ЖЖ ИИ"
CONFIRM_TEXT = """Здравствуйте!

Этот адрес указали в форме подписки на "ЖЖ ИИ" на сайте nowater.tech. ЖЖ ИИ - личный дневник о применении ИИ для руководителей. Письмо приходит 28-го числа каждого месяца.

Подписка начнет действовать после подтверждения по ссылке:
{link}

Ссылка действует 7 дней. Если адрес оставили не вы, ничего делать не нужно: без подтверждения письма приходить не будут.

Виктория Уткина
NOWATER.TECH

{foot}
{off}
{unsubscribe}
"""
# Подвал письма подтверждения: что делает ссылка и сама ссылка отписки, оформление как в письме выпуска
# (digest/render.py). Причину письма подвал не повторяет: с нее письмо начинается.
CONFIRM_FOOT = "Заявку можно удалить сразу, не дожидаясь 7 дней"
CONFIRM_OFF = "Отписаться от рассылки"
_FONT = "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Helvetica Neue',Helvetica,Arial,sans-serif;color:#EEF2F8;"
# Рамка письма шлюза: темный фон, колонка 552 пикселя, сверху имя сайта. Она одна у письма подтверждения и у приветственного.
_LETTER_OPEN = (
    '<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
    '<meta name="color-scheme" content="dark"><title>{subject}</title></head>'
    '<body style="margin:0;padding:0;background-color:#131417;">'
    '<table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%"><tr>'
    '<td align="center" bgcolor="#131417" style="background-color:#131417;padding:32px 24px 48px 24px;">'
    '<table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="max-width:552px;"><tr><td align="left">'
    '<p style="margin:0;' + _FONT + 'font-size:13px;line-height:18px;font-weight:700;letter-spacing:0.02em;">NOWATER.TECH</p>'
)
_LETTER_CLOSE = "</td></tr></table></td></tr></table></body></html>"
CONFIRM_HTML = (
    _LETTER_OPEN +
    '<p style="margin:40px 0 0 0;' + _FONT + 'font-size:26px;line-height:33px;font-weight:700;">Подтверждение подписки на&nbsp;ЖЖ&nbsp;ИИ</p>'
    '<p style="margin:16px 0 0 0;' + _FONT + 'font-size:17px;line-height:27px;">Этот адрес указали в&nbsp;форме подписки на&nbsp;сайте nowater.tech. '
    'ЖЖ&nbsp;ИИ&nbsp;- личный дневник о&nbsp;применении ИИ для&nbsp;руководителей. Письмо приходит 28-го числа каждого месяца.</p>'
    '<table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="margin-top:32px;"><tr>'
    '<td align="center" bgcolor="#E4A9CE" style="background-color:#E4A9CE;">'
    '<a href="{link}" target="_blank" style="display:block;padding:19px 20px;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Helvetica,Arial,sans-serif;'
    'font-size:17px;line-height:22px;font-weight:700;color:#131417;text-decoration:none;">Подтвердить подписку &rarr;</a></td></tr></table>'
    '<p style="margin:32px 0 0 0;' + _FONT + 'font-size:17px;line-height:27px;">Ссылка действует 7&nbsp;дней. Если адрес оставили не&nbsp;вы, '
    'ничего делать не&nbsp;нужно: без&nbsp;подтверждения письма приходить не&nbsp;будут.</p>'
    '<p style="margin:40px 0 0 0;' + _FONT + 'font-size:13px;line-height:18px;font-weight:700;">Виктория Уткина</p>'
    '<p style="margin:2px 0 0 0;' + _FONT + 'font-size:13px;line-height:18px;">NOWATER.TECH</p>'
    '<p style="margin:32px 0 0 0;' + _FONT + 'font-size:13px;line-height:20px;">Заявку можно удалить сразу, не&nbsp;дожидаясь 7&nbsp;дней</p>'
    '<p style="margin:8px 0 0 0;' + _FONT + 'font-size:13px;line-height:20px;"><a href="{unsubscribe}" target="_blank" '
    'style="font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Helvetica,Arial,sans-serif;font-size:13px;line-height:20px;'
    'font-weight:700;color:#E4A9CE;text-decoration:underline;">{off}</a></p>'
    + _LETTER_CLOSE
)


def confirmation(mail: dict, to: str, key: str) -> EmailMessage:
    """Текст письма подтверждения задан здесь целиком: сайт передает шлюзу только адрес и ключ.
    Тот же ключ стоит в ссылке отписки в подвале: заявку удаляет кнопка на странице, а не сам переход.

    Заголовков отписки в один клик у этого письма нет. По ним почтовая программа показывает свою кнопку
    отписки, и ее запрос удалил бы заявку мимо кнопки на странице. Удаленную заявку человек уже не
    подтвердит. Такие заголовки несут только письма подтвердившим: письмо выпуска и приветственное."""
    link, off = f"{CONFIRM}?k={key}", f"{UNSUBSCRIBE}?k={key}"
    page = (CONFIRM_HTML.replace("{subject}", html.escape(CONFIRM_SUBJECT)).replace("{link}", link)
            .replace("{unsubscribe}", off).replace("{off}", html.escape(CONFIRM_OFF)))
    text = CONFIRM_TEXT.format(link=link, foot=CONFIRM_FOOT, off=CONFIRM_OFF, unsubscribe=off)
    return message(mail, CONFIRM_SUBJECT, text, page, to=to, bulk=False)


# ---------- приветственное письмо ----------
# Уходит один раз, после подтверждения подписки. Слова письма - Виктории, от 01.01.2027: без ее просьбы они
# не меняются. Шлюз добавляет к ним только ссылки.
WELCOME_SUBJECT = "ЖЖ ИИ: подписка подтверждена"
WELCOME_HELLO = "Здравствуйте,"
WELCOME_THANKS = 'Спасибо за доверие и подписку на "ЖЖ ИИ". Выпуски выходят каждое 28-е число месяца'
# Абзац о форме из трех частей: слова до ссылки, слова ссылки и слова после нее.
WELCOME_TASK = ("Если у вас есть рабочая задача для ИИ, ", "заполните форму", ", и в следующих выпусках я предложу решение на обезличенный запрос")
WELCOME_WRITE = "Идеи, вопросы и комментарии присылайте на мой личный ящик"
WELCOME_VALUE = "Мне ценно каждое письмо, ведь в этом и есть смысл ЖЖ: живой обмен опытом и мнениями"
WELCOME_BYE = "До скорого!"
WELCOME_NAME = "Виктория Уткина"
WELCOME_ROLE = 'Владелица бюро "Без Воды"'
WELCOME_SAMPLE = "Пример выпуска"
WELCOME_OFF = "Отписаться в 1 клик"
_LINK = "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;font-weight:700;color:#E4A9CE;text-decoration:underline;"


def _words(text: str) -> str:
    """Слова письма для верстки: знаки разметки экранированы, короткое слово не остается в конце строки."""
    glued = re.sub(r"(?<!\S)([0-9A-Za-zА-Яа-я]{1,2}) ", r"\1&nbsp;", html.escape(text, quote=False))
    return glued.replace("ЖЖ ИИ", "ЖЖ&nbsp;ИИ")


def _par(inner: str, top: int, size: int = 17, line: int = 27, bold: bool = False) -> str:
    weight = "font-weight:700;" if bold else ""
    return f'<p style="margin:{top}px 0 0 0;{_FONT}font-size:{size}px;line-height:{line}px;{weight}">{inner}</p>'


def _link(href: str, words: str, size: int, line: int) -> str:
    return f'<a href="{html.escape(href, quote=True)}" target="_blank" style="{_LINK}font-size:{size}px;line-height:{line}px;">{words}</a>'


def sample_page(paths: Paths) -> str:
    """Адрес выпуска для ссылки "Пример выпуска". Пусто, пока выпуск не назван в SAMPLE_ISSUE или его страницы нет на сайте."""
    number = str(SAMPLE_ISSUE)
    return URL.format(number) if NUMBER.fullmatch(number) and paths.page(number).exists() else ""


def welcome(mail: dict, to: str, key: str, sample: str = "") -> EmailMessage:
    """Приветственное письмо подписчику, который подтвердил адрес. Три его части зависят от настроек:
      - абзац о форме стоит, когда в TASK_FORM записан адрес формы;
      - абзац с личным ящиком автора стоит, когда в настройках почты есть contact. Этот адрес записывает
        deploy/setup-digest.sh --mail, в репозиторий он не попадает;
      - ссылка "Пример выпуска" стоит, когда в sample пришел адрес опубликованного выпуска.
    Ссылка отписки личная, как в письме выпуска: переход по ней отписывает сразу."""
    off = f"{UNSUBSCRIBE}?k={key}"
    contact = str(mail.get("contact") or "")
    text = [WELCOME_HELLO, WELCOME_THANKS, ""]
    body = [_par(f"{_words(WELCOME_HELLO)}<br>{_words(WELCOME_THANKS)}", 40)]
    if TASK_FORM:
        before, words, after = WELCOME_TASK
        text += [before + words + after, TASK_FORM, ""]
        body.append(_par(_words(before) + _link(TASK_FORM, _words(words), 17, 27) + _words(after), 16))
    if contact:
        text += [f"{WELCOME_WRITE} {contact}", ""]
        body.append(_par(f"{_words(WELCOME_WRITE)} {_link('mailto:' + contact, html.escape(contact), 17, 27)}", 16))
    text += [WELCOME_VALUE, WELCOME_BYE, "", WELCOME_NAME, WELCOME_ROLE, ""]
    body.append(_par(f"{_words(WELCOME_VALUE)}<br>{_words(WELCOME_BYE)}", 16))
    body.append(_par(_words(WELCOME_NAME), 40, 13, 18, bold=True))
    body.append(_par(_words(WELCOME_ROLE), 2, 13, 18))
    links = []
    if sample:
        text += [WELCOME_SAMPLE, sample, ""]
        links.append(_link(sample, _words(WELCOME_SAMPLE), 13, 20))
    text += [WELCOME_OFF, off]
    links.append(_link(off, _words(WELCOME_OFF), 13, 20))
    body.append(_par("&nbsp;&nbsp;|&nbsp;&nbsp;".join(links), 32, 13, 20))
    page = _LETTER_OPEN.replace("{subject}", html.escape(WELCOME_SUBJECT)) + "".join(body) + _LETTER_CLOSE
    return message(mail, WELCOME_SUBJECT, "\n".join(text) + "\n", page, to=to, unsubscribe=off, bulk=False)


# ---------- учет отправки выпуска ----------

DONE = ("sent", "sending", "refused")  # этим адресам письмо выпуска больше не отправляется


def ledger(paths: Paths, number: str, damaged_ok: bool = False) -> dict[str, str]:
    """Что известно о каждом адресе выпуска: последняя запись важнее. sending без продолжения -
    отправка оборвалась, и неизвестно, ушло ли письмо. Для отправки годится только целый учет: по
    поврежденному не видно, кому письмо уже ушло. damaged_ok - для подсчета, когда отправки уже не будет."""
    state: dict[str, str] = {}
    try:
        raw = paths.mark(number, "ledger").read_bytes()
        text = raw.decode("utf-8")
    except FileNotFoundError:
        return state
    except (OSError, UnicodeDecodeError) as error:
        if not damaged_ok:
            raise GatewayError(f"учет отправки выпуска {number} не читается: письмо не отправляем, нужен разбор на сервере") from error
        try:
            text = paths.mark(number, "ledger").read_bytes().decode("utf-8", "replace")
        except OSError:
            return state
    for line in text.splitlines():
        try:
            entry = json.loads(line)
            state[str(entry["a"])] = str(entry["s"])
        except SPOILED:
            continue
    return state


def record(paths: Paths, number: str, address: str, status: str, at: float) -> None:
    """Запись ложится на диск до разговора с почтовым сервером: после сбоя шлюз знает, кому письмо могло уйти.
    at - время записи по часам шлюза: по времени первой записи tidy находит учет, который больше не нужен."""
    line = (json.dumps({"a": address, "s": status, "t": int(at)}, ensure_ascii=False) + "\n").encode("utf-8")
    descriptor = os.open(paths.mark(number, "ledger"), os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        # Прошлая запись могла оборваться на середине строки. Новая начинается с новой строки, иначе обе пропали бы.
        size = os.lseek(descriptor, 0, os.SEEK_END)
        cut = size > 0 and os.pread(descriptor, 1, size - 1) != b"\n"
        os.write(descriptor, (b"\n" if cut else b"") + line)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def count(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    return f"{n} {few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many}"


def deliver(paths: Paths, number: str, data: dict, digest: str, mail: dict, mailer: Mailer, now: Callable[[], float]) -> str:
    people = subscribers(paths)
    before = ledger(paths, number)
    todo = [(a, k) for a, k in people if before.get(a) not in DONE]
    # Адрес, на котором отправка уже останавливалась, идет последним: один ящик не задерживает остальных.
    todo.sort(key=lambda person: before.get(person[0]) == "failed")
    budget = ISSUE_PER_DAY - spent(paths, now(), "issue")
    refused: dict[str, str] = {}
    problem: GatewayError | None = None
    accepted = 0
    if todo and budget > 0:
        server = None
        streak = 0
        try:
            server = mailer(mail)
            for index, (address, key) in enumerate(todo[:budget]):
                if index:
                    time.sleep(BETWEEN)
                link = f"{UNSUBSCRIBE}?k={key}"
                record(paths, number, address, "sending", now())
                try:
                    server.send(message(mail, data["subject"], data["text"].replace(UNSUBSCRIBE, link),
                                        data["html"].replace(UNSUBSCRIBE, link), unsubscribe=link), address)
                except Refused as error:
                    if 400 <= error.code < 500:
                        record(paths, number, address, "failed", now())
                        raise NotSent(f"почтовый сервер временно не принимает письма: {code_of(error.reply)}", PAUSE_TEMPORARY, error.reply) from error
                    record(paths, number, address, "refused", now())
                    refused[address] = error.reply
                    streak += 1
                    if streak >= STREAK:
                        raise NotSent("почтовый сервер отказал трем адресам подряд: похоже на ограничение рассылки", PAUSE_REFUSED) from error
                    continue
                except NotSent:
                    record(paths, number, address, "failed", now())
                    raise
                record(paths, number, address, "sent", now())
                spend(paths, now(), "issue")
                accepted += 1
                streak = 0
        except NotSent as error:
            set_pause(paths, now(), error.pause, str(error), reply=error.reply)
            problem = error
        except Unclear as error:
            # Запись sending осталась без продолжения: этому адресу письмо выпуска больше не уйдет.
            spend(paths, now(), "issue")
            set_pause(paths, now(), PAUSE_NETWORK, str(error), reply=error.reply)
            problem = error
        finally:
            if server:
                server.close()

    state = ledger(paths, number)
    left = [a for a, _ in people if state.get(a) not in DONE]
    total = {status: sum(1 for a, _ in people if state.get(a) == status) for status in DONE}
    if accepted or refused or problem:  # пустой заход при исчерпанном лимите журнал не засоряет
        log(paths, now(), action="send", number=number, sha256=digest, subscribers=len(people), accepted=accepted,
            refused=len(refused), refused_addresses=refused, left=len(left), error=str(problem) if problem else "")
    if problem:
        raise type(problem)(f"{problem}. Отправлено сейчас: {accepted}, осталось: {len(left)}. Повтор после паузы шлюз сделает сам")
    if left:
        return (f"письмо выпуска {number} отправлено сейчас: {accepted}, всего: {total['sent']} из {len(people)}. "
                f"Суточный лимит ящика исчерпан, остальным ({len(left)}) письмо уйдет завтра")

    summary = {"sha256": digest, "at": now(), "subscribers": len(people), "sent": total["sent"], "refused": total["refused"], "unknown": total["sending"]}
    write_atomic(paths.mark(number, "sent"), json.dumps(summary).encode(), 0o600)
    paths.mark(number, "ledger").unlink(missing_ok=True)  # адреса дальше не нужны: в отметке остаются только числа
    answer = f"письмо выпуска {number} отправлено подписчикам: {total['sent']}, каждому скрытой копией"
    if not people:
        answer = f"подтвержденных подписчиков нет: письмо выпуска {number} никому не отправлено"
    if total["refused"]:
        answer += f", почтовый сервер не принял: {total['refused']} (адреса и ответы сервера - в журнале шлюза)"
    if total["sending"]:
        answer += f", итог неизвестен: {total['sending']} (разговор с почтовым сервером оборвался, второй раз этим адресам не отправляем)"
    log(paths, now(), action="sent", number=number, **{k: v for k, v in summary.items() if k != "at"})
    if people and not pause_left(paths, now()):
        try:  # короткий итог отправителю: без него о рассылке говорил бы только журнал на сервере
            server = mailer(mail)
            try:
                server.send(message(mail, f"ЖЖ ИИ, выпуск {number}: письмо отправлено подписчикам",
                                    f"{answer[0].upper()}{answer[1:]}.\n\nСтраница выпуска: {URL.format(number)}\n"), owner(mail))
            finally:
                server.close()
        except (GatewayError, Refused):
            pass
    return answer


def queued(paths: Paths) -> list[Path]:
    """Файлы очереди сайта по порядку: заявки на письмо подтверждения (*.json) и на приветственное письмо
    (*.welcome). Время заявки стоит в начале имени файла."""
    box = paths.site / "outbox"
    if not box.is_dir():
        return []
    return sorted([*box.glob("*.json"), *box.glob("*" + WELCOME)], key=lambda path: path.name)


def sift(paths: Paths, now: float) -> tuple[list[tuple[Path, str, str]], int]:
    """Очередь сайта без негодных и просроченных заявок: их файлы удаляются. Так делают команды
    outbox и tidy, и во время паузы тоже: адрес не лежит в очереди дольше двух суток.
    Возвращает заявки по порядку (файл, адрес, ключ) и число удаленных."""
    queue: list[tuple[Path, str, str]] = []
    dropped = 0
    for path in queued(paths):
        item = read_json(path)
        to, key = str(item.get("to", "")).strip().lower(), str(item.get("key", ""))
        try:
            old = now - path.stat().st_mtime > OUTBOX_MAX_AGE
        except OSError:
            continue  # файл уже убрал сайт: у него своя уборка очереди
        if old or not address_ok(to) or not KEY.fullmatch(key):
            path.unlink(missing_ok=True)
            dropped += 1
        else:
            queue.append((path, to, key))
    return queue, dropped


def outbox(paths: Paths, mailer: Mailer, now: Callable[[], float]) -> str:
    """Письма из очереди сайта: со ссылкой подтверждения и приветственные. Сайт кладет в очередь файл с адресом
    и ключом, текст обоих писем задан здесь.

    Приветственное письмо уходит только адресу из базы подтвердивших, с тем же ключом: заявку на чужой или уже
    отписанный адрес шлюз удаляет без письма. Пока база не читается, такие заявки ждут, письма подтверждения идут.
    Суточных счетов у приветственных писем два: свой, WELCOME_PER_DAY, и общий с письмами выпуска,
    ISSUE_PER_DAY. Остановки и паузы у обоих видов писем общие.

    Адреса в очереди пишут посетители сайта. Поэтому сбой на заявке сам по себе не останавливает всю почту:
    о ящике отправителя шлюз судит только по ответу сервера о самом ящике.
      - Сервер не принял адрес из заявки или оборвал на ней разговор до передачи письма. Шлюз на новом
        соединении спрашивает, примет ли сервер письмо на ящик отправителя. Примет - дело в заявке: после
        постоянного отказа она удаляется, после временного отказа или обрыва ждет час и идет последней,
        вторая такая остановка ее удаляет. Не примет - ограничен сам ящик: ждет вся почта (PAUSE), заявка
        остается. Спросить не удалось - шлюз о ящике не судит: ждет только очередь (CONFIRM_PAUSE).
      - Сервер не принял ящик отправителя еще до адреса из заявки: ждет вся почта, заявка остается.
      - Сервер принял адрес, но не принял само письмо. По ответу не видно, в заявке дело или в ящике: ждет
        только очередь, заявка идет последней. Если после паузы другим заявкам письма приняты, а этой снова
        нет, она удаляется.
      - Разговор оборвался, когда письмо уже передавалось: оно могло уйти. Заявка удаляется, ждет только очередь."""
    queue, dropped = sift(paths, now())
    marks = deferred(paths)
    names = {path.name for path, _, _ in queue}
    if any(name not in names for name in marks):
        marks = {name: mark for name, mark in marks.items() if name in names}
        set_deferred(paths, marks)
    if not queue and not dropped:
        return "очередь подтверждений пуста"
    waiting = pause_left(paths, now()) or pause_left(paths, now(), CONFIRM_PAUSE)
    if waiting:
        if dropped:
            log(paths, now(), action="outbox", sent=0, dropped=dropped)
        return f"{waiting}. В очереди подтверждений: {len(queue)}"
    queue.sort(key=lambda item: item[0].name in marks)
    server = None
    sent = 0
    greeted = 0  # сколько из отправленных писем - приветственные
    base: set[tuple[str, str]] | None = None
    base_closed = False

    def struck(name: str, kind: str) -> bool:
        return kind in marks.get(name, {}).get("why", [])

    def strike(name: str, kind: str, wait: int) -> None:
        mark = marks.setdefault(name, {"at": 0.0, "why": []})
        mark["at"] = now() + wait
        if kind not in mark["why"]:
            mark["why"].append(kind)
        set_deferred(paths, marks)

    def drop(path: Path, to: str, reply: str) -> None:
        nonlocal dropped
        path.unlink(missing_ok=True)
        dropped += 1
        log(paths, now(), action=f"{'welcome' if path.suffix == WELCOME else 'confirm'}-refused", address=to, reply=reply)

    try:
        mail = settings(paths) if queue else {}
        for path, to, key in queue:
            name = path.name
            if marks.get(name, {}).get("at", 0) > now():
                continue  # на этой заявке шлюз недавно останавливался: ее время еще не пришло
            hello = path.suffix == WELCOME
            kind = "welcome" if hello else "confirm"
            if hello:
                if spent(paths, now(), "welcome") >= WELCOME_PER_DAY or spent(paths, now(), "issue") >= ISSUE_PER_DAY:
                    continue
                if base is None and not base_closed:
                    try:
                        base = set(subscribers(paths))
                    except GatewayError:
                        base_closed = True
                if base is None:
                    continue  # база не читается: по ней шлюз сверяет адрес, поэтому приветствие ждет
                if (to, key) not in base:
                    path.unlink(missing_ok=True)  # адреса с таким ключом в базе нет: человек уже отписался или заявка чужая
                    dropped += 1
                    continue
            elif spent(paths, now(), "confirm") >= CONFIRM_PER_DAY:
                continue
            if server is None:
                server = mailer(mail)  # сбой здесь от заявок не зависит: по нему ждет вся почта
            elif sent:
                time.sleep(BETWEEN)
            try:
                server.send(welcome(mail, to, key, sample_page(paths)) if hello else confirmation(mail, to, key), to)
            except SenderRefused:
                raise  # до адреса из заявки дело не дошло: сервер не принял сам ящик отправителя
            except (Refused, Broken) as error:
                stop = "address" if isinstance(error, Refused) else "broken"
                final = isinstance(error, Refused) and not 400 <= error.code < 500
                # Новое соединение: что бы ни случилось с прежним, на ответ о ящике отправителя это не влияет.
                server.close()
                server = None
                time.sleep(BETWEEN)
                try:
                    server = mailer(mail)
                    code, answer = server.probe(mail["from"], owner(mail))
                except NotSent as trouble:
                    # Спросить не удалось. По сбою на заявке посетителя шлюз о ящике не судит: заявка идет
                    # в конец очереди, вторая такая остановка ее удаляет, ждет только очередь.
                    if struck(name, stop):
                        drop(path, to, error.reply)
                    else:
                        strike(name, stop, PAUSE_TEMPORARY)
                    raise Held(f"{trouble}. О ящике отправителя шлюз не судит, ждет только очередь подтверждений",
                               PAUSE_NETWORK, trouble.reply) from error
                if code not in (250, 251):
                    # Срок паузы - по ответу о самом ящике, а не по ответу на адрес из заявки.
                    raise NotSent(f"почтовый сервер не принимает письма и на ящик отправителя: {code_of(answer)}",
                                  PAUSE_TEMPORARY if 400 <= code < 500 else PAUSE_REFUSED, answer) from error
                if final or struck(name, stop):
                    drop(path, to, error.reply)
                else:
                    strike(name, stop, PAUSE_TEMPORARY)
                    # Заявка еще ждет письма: ее адрес в журнал не пишется. Туда попадает адрес с окончательным отказом.
                    log(paths, now(), action=f"{kind}-later", why=stop, reply=code_of(error.reply))
                break  # одна такая заявка за запуск: следующий запуск через минуту
            except NotSent as error:
                if struck(name, "letter") and sent:
                    drop(path, to, error.reply)
                    break  # другим письма только что приняты: дело в этой заявке, очередь не ждет
                strike(name, "letter", error.pause)
                raise Held(str(error), error.pause, error.reply) from error
            except Unclear as error:
                path.unlink(missing_ok=True)  # письмо могло уйти: второй раз его не отправляем
                spend(paths, now(), kind)
                if hello:
                    spend(paths, now(), "issue")
                raise Held(str(error), PAUSE_NETWORK, error.reply) from error
            path.unlink(missing_ok=True)
            spend(paths, now(), kind)
            if hello:
                spend(paths, now(), "issue")  # общий счет писем подписчикам: письму выпуска в этот день останется меньше
                greeted += 1
            sent += 1
    except Held as error:
        set_pause(paths, now(), error.pause, str(error), CONFIRM_PAUSE, error.reply)
        raise
    except NotSent as error:
        set_pause(paths, now(), error.pause, str(error), reply=error.reply)
        raise
    finally:
        if server:
            server.close()
        if sent or dropped:
            log(paths, now(), action="outbox", sent=sent, dropped=dropped)
    left = queued(paths)
    asked = sum(1 for path in left if path.suffix != WELCOME)
    answer = f"письма со ссылкой подтверждения: отправлено {sent - greeted}, отброшено {dropped}"
    if greeted:
        answer += f", приветственные письма: отправлено {greeted}"
    rest = len(left)
    if asked and spent(paths, now(), "confirm") >= CONFIRM_PER_DAY:
        answer += f", до завтра ждут {asked}: суточный лимит {CONFIRM_PER_DAY}"
        rest -= asked
    return answer + (f", ждут своей очереди: {rest}" if rest else "")


def mailcheck(paths: Paths, stdin: BinaryIO, mailer: Mailer, now: Callable[[], float]) -> str:
    """Проверка почты без письма: вход на почтовый сервер и вопрос, примет ли он письмо от отправителя на адрес
    контрольной копии. Настройки приходят потоком ввода: так deploy/setup-digest.sh --mail проверяет новый ящик
    до записи. Пустой ввод - проверяются настройки, с которыми шлюз работает сейчас. Паузу шлюз по этой
    проверке не ставит и в журнал ничего не пишет."""
    raw = stdin.read(MAX_SETTINGS + 1)
    if len(raw) > MAX_SETTINGS:
        raise GatewayError("настройки почты больше 16 КБ")
    if raw.strip():
        try:
            candidate = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as error:
            raise GatewayError("настройки почты должны быть в формате JSON") from error
        mail = checked(candidate, "нужны host, user, password и from")
    else:
        mail = settings(paths)
        waiting = pause_left(paths, now())
        if waiting:  # действующий ящик на паузе после отказа: новая попытка продлила бы его блокировку
            raise GatewayError(waiting)
    server = mailer(mail)
    try:
        code, answer = server.probe(mail["from"], owner(mail))
    finally:
        server.close()
    if code not in (250, 251):
        raise GatewayError(f"почтовый сервер не принимает письма от этого отправителя: {code_of(answer)}")
    return f"почта работает: сервер {mail['host']} принял вход и адрес отправителя"


def run(command: str, stdin: BinaryIO, paths: Paths, mailer: Mailer = Smtp, now: Callable[[], float] = time.time) -> str:
    words = command.split()
    known = len(words) == 2 and words[0] in ("publish", "test", "send", "status") and NUMBER.fullmatch(words[1])
    if words not in (["outbox"], ["tidy"], ["mailcheck"]) and not known:
        raise GatewayError("команды: publish | test | send | status НОМЕР, например publish 7, а также outbox, tidy и mailcheck")
    with open(paths.state / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if words[0] != "status":  # status только читает: его запускают и руками, от другого пользователя
            tidy(paths, now())
        if words == ["tidy"]:
            # Только сроки хранения. Эту команду запускает свой таймер, и он работает при остановленной рассылке.
            _, dropped = sift(paths, now())
            if dropped:
                log(paths, now(), action="outbox", sent=0, dropped=dropped)
            return "сроки хранения проверены"
        if words == ["outbox"]:
            return outbox(paths, mailer, now)
        if words == ["mailcheck"]:
            return mailcheck(paths, stdin, mailer, now)
        action, number = words
        url = URL.format(number)
        sent, started = paths.mark(number, "sent"), paths.mark(number, "ledger")

        if action == "status":
            def when(path: Path) -> str:
                return moscow(path.stat().st_mtime) if path.exists() else "нет"
            done = read_json(sent)
            progress = sum(1 for status in ledger(paths, number, damaged_ok=True).values() if status == "sent")
            closed = ", выпуск закрыт без досылки: прошло больше 3 суток" if done.get("stale") else ""
            return "\n".join([
                f"страница {url}: {when(paths.page(number))}",
                f"контрольная копия: {when(paths.mark(number, 'test'))}",
                f"письмо подписчикам: {when(sent)}" + (f", отправлено {done.get('sent', 0)}{closed}" if done else f", в работе, отправлено {progress}" if started.exists() else ""),
                "\n".join(pause for pause in (pause_left(paths, now()), pause_left(paths, now(), CONFIRM_PAUSE)) if pause) or "почта работает",
            ])

        if action == "publish":
            if sent.exists() or started.exists():
                raise GatewayError("письмо этого выпуска уже отправляется, страницу после отправки не меняем")
            page = read_limited(stdin, MAX_PAGE, "страница")
            text = page.decode("utf-8")
            if not text.lstrip().lower().startswith("<!doctype html") or "NOWATER:BRAND:BEGIN" not in text:
                raise GatewayError("это не страница из digest/render.py: нет оформления nowater.tech")
            write_atomic(paths.page(number), page, 0o644)
            log(paths, now(), action="publish", number=number, sha256=hashlib.sha256(page).hexdigest(), bytes=len(page))
            return f"опубликовано: {url}"

        data, digest, send_at = letter(read_limited(stdin, MAX_MAIL, "письмо"), number)
        if not paths.page(number).exists():
            raise GatewayError(f"сначала опубликуйте страницу: publish {number}")
        if sent.exists():
            raise GatewayError("письмо этого выпуска уже отправлено, второй раз не отправляем")
        mail = settings(paths)
        waiting = pause_left(paths, now())
        if waiting:
            raise GatewayError(waiting)

        if action == "test":
            if started.exists():
                raise GatewayError("письмо этого выпуска уже отправляется, новая контрольная копия не нужна")
            server = None
            try:
                server = mailer(mail)
                server.send(message(mail, data["subject"], data["text"], data["html"]), owner(mail))
            except Refused as error:
                # Сервер не принимает письмо на сам ящик отправителя: так выглядит ограничение ящика. Если копия
                # идет на отдельный адрес, отказ говорит о нем же или об отправителе: подписчикам письмо без копии
                # все равно не уйдет, поэтому почта ждет так же.
                whose = "адрес отправителя" if owner(mail) == mail["from"] else "адрес контрольной копии"
                refusal = NotSent(f"почтовый сервер не принял {whose}: {code_of(error.reply)}",
                                  PAUSE_TEMPORARY if 400 <= error.code < 500 else PAUSE_REFUSED, error.reply)
                set_pause(paths, now(), refusal.pause, str(refusal), reply=refusal.reply)
                raise refusal from error
            except NotSent as error:
                set_pause(paths, now(), error.pause, str(error), reply=error.reply)
                raise
            finally:
                if server:
                    server.close()
            write_atomic(paths.mark(number, "test"), json.dumps({"sha256": digest, "at": now()}).encode(), 0o600)
            log(paths, now(), action="test", number=number, sha256=digest)
            return f"контрольная копия отправлена на {owner(mail)}, подписчикам письмо уйдет не раньше {moscow(max(send_at, now() + HOLD))} по Москве"

        tested = read_json(paths.mark(number, "test"))
        if tested.get("sha256") != digest:
            raise GatewayError("это письмо еще не уходило контрольной копией. Сначала test, потом send")
        if now() < send_at:
            raise GatewayError(f"рано: отправка назначена на {moscow(send_at)} по Москве")
        if now() < float(tested.get("at", 0)) + HOLD:
            raise GatewayError(f"рано: после контрольной копии должно пройти 30 минут, отправка не раньше {moscow(float(tested['at']) + HOLD)} по Москве")
        if now() > send_at + FRESH:
            raise GatewayError(f"выпуск устарел: отправка была назначена на {moscow(send_at)} по Москве, прошло больше 3 суток. Письмо не отправляем")
        return deliver(paths, number, data, digest, mail, mailer, now)


def main() -> int:
    try:
        print(run(os.environ.get("SSH_ORIGINAL_COMMAND") or " ".join(sys.argv[1:]), sys.stdin.buffer, Paths()))
        return 0
    except GatewayError as error:
        print(f"ошибка: {error}", file=sys.stderr)
        return 1
    except UnicodeDecodeError:
        print("ошибка: страница должна быть в кодировке UTF-8", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

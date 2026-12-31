#!/usr/bin/python3 -I
"""Шлюз "Дайджеста ИИ" на сервере nowater.tech: публикует страницу выпуска, отправляет письмо
подписчикам и письма со ссылкой подтверждения подписки.

Работает от пользователя radar, ставится deploy/setup-digest.sh в /usr/local/sbin/nowater-digest.
Запускают его два таймера на сервере: наблюдатель выпуска (deploy/digest_watch.py) и разбор очереди
подтверждений. Команда приходит в SSH_ORIGINAL_COMMAND или словами запуска, данные - потоком ввода:

  publish N  < page.html   страница на https://nowater.tech/digest/N
  test N     < mail.json   контрольная копия письма только на ящик отправителя
  send N     < mail.json   письмо подписчикам, каждому один раз
  status N                 что уже сделано
  outbox                   письма со ссылкой подтверждения из очереди сайта

N - номер выпуска. Почта та же, что у AI-радара: /etc/nowater-radar/mail.json. Подписчиков шлюз
читает из файла сайта (src/lib/server-digest.ts) и сам его не меняет.

Согласования выпуска нет: это решение Виктории. Вместо него работают четыре правила:
  - подписчикам уходит только то письмо, которое уже ушло Виктории контрольной копией;
  - письмо уходит не раньше времени send_at из mail.json и не раньше чем через 30 минут после
    контрольной копии: за это время выпуск можно остановить (digest/README.md);
  - письмо уходит каждому адресу один раз. Если разговор с почтовым сервером оборвался и неясно,
    ушло ли письмо, этому адресу оно второй раз не отправляется;
  - выпуск старше 3 суток не отправляется.

Каждый подписчик получает свое письмо скрытой копией: в поле "Кому" стоит адрес отправителя, как у
AI-радара (решение Виктории от 22.12.2026). Письма отличаются одной ссылкой - личной ссылкой отписки.

Почтовый ящик один на радар, дайджест и переписку, поэтому шлюз его бережет: в сутки не больше
ISSUE_PER_DAY писем выпуска и CONFIRM_PER_DAY писем подтверждения. После отказа почтового сервера
шлюз не обращается к почте до конца паузы: каждая новая попытка продлевает блокировку ящика на сутки.

В ответах шлюза адресов подписчиков нет: ответы попадают в журнал наблюдателя. Адрес, который не
принял почтовый сервер, и ответ сервера по нему остаются в журнале шлюза на сервере на 30 дней.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import html
import json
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
EMAIL = re.compile(r"[^@\s<>\"',;:\\]+@[^@\s<>\"',;:\\]+\.[a-zA-Z]{2,}")
KEY = re.compile(r"[A-Za-z0-9_-]{20,64}")
SITE = "https://nowater.tech"
URL = SITE + "/digest/{}"
UNSUBSCRIBE = SITE + "/digest/otpiska"
CONFIRM = SITE + "/digest/podtverzhdenie"
MSK = dt.timezone(dt.timedelta(hours=3))
MAX_PAGE = 8 * 1024 * 1024
MAX_MAIL = 2 * 1024 * 1024

ISSUE_PER_DAY = 200           # писем выпуска в сутки: лимит ящика Яндекса через SMTP - 300 получателей
CONFIRM_PER_DAY = 40          # писем со ссылкой подтверждения в сутки
HOLD = 30 * 60                # секунд от контрольной копии до отправки подписчикам
FRESH = 3 * 24 * 3600         # секунд после send_at, пока выпуск еще отправляется
PAUSE_NETWORK = 15 * 60       # пауза, если почтовый сервер не ответил
PAUSE_TEMPORARY = 60 * 60     # пауза после временного отказа
PAUSE_REFUSED = 24 * 3600 + 600  # пауза после отказа: блокировка ящика длится сутки от последней попытки
OUTBOX_MAX_AGE = 2 * 24 * 3600
LOG_DAYS = 30                 # дней хранится строка журнала: в нем бывают адреса, которые не принял почтовый сервер
BETWEEN = 1.0                 # секунд между письмами одной пачки


class GatewayError(Exception):
    """Команда не выполнена. Текст понятен человеку."""


class NotSent(GatewayError):
    """Письмо точно не ушло. pause - на сколько секунд шлюз перестает обращаться к почте."""

    def __init__(self, text: str, pause: int = 0):
        super().__init__(text)
        self.pause = pause


class Unclear(GatewayError):
    """Письмо передавалось, и неизвестно, принял ли его почтовый сервер."""


class Refused(Exception):
    """Почтовый сервер не принял адрес получателя."""

    def __init__(self, code: int, text: bytes | str):
        self.code = code
        self.reply = f"{code} {text.decode('utf-8', 'replace') if isinstance(text, bytes) else text}".strip()
        super().__init__(self.reply)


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
            raise NotSent(f"не удалось подключиться к почтовому серверу {host}:{port}: {error}", PAUSE_NETWORK) from error
        try:
            self.server.login(settings["user"], settings["password"])
        except (smtplib.SMTPException, OSError) as error:
            self.close()
            raise NotSent("почтовый сервер не принял логин или пароль приложения", PAUSE_REFUSED) from error

    def send(self, message: EmailMessage, to: str) -> None:
        try:
            self.server.send_message(message, to_addrs=[to])
        except smtplib.SMTPRecipientsRefused as error:
            raise Refused(*error.recipients.get(to, (0, b""))) from error
        except (smtplib.SMTPSenderRefused, smtplib.SMTPDataError) as error:
            # Отказ до письма или в ответ на письмо: оно не принято.
            reply = error.smtp_error.decode("utf-8", "replace") if isinstance(error.smtp_error, bytes) else error.smtp_error
            pause = PAUSE_TEMPORARY if 400 <= error.smtp_code < 500 else PAUSE_REFUSED
            raise NotSent(f"почтовый сервер отказался принять письмо: {error.smtp_code} {reply}", pause) from error
        except (smtplib.SMTPException, OSError) as error:
            raise Unclear(f"письмо передавалось, но почтовый сервер оборвал разговор: {error}") from error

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
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def moscow(moment: float, pattern: str = "%d.%m.%Y %H:%M") -> str:
    return dt.datetime.fromtimestamp(moment, MSK).strftime(pattern)


def _logged_at(line: str) -> str:
    try:
        return str(json.loads(line).get("at", ""))
    except (ValueError, AttributeError):
        return ""


def log(paths: Paths, now: float, **entry: object) -> None:
    """Строка в журнал шлюза. Строки старше LOG_DAYS дней уходят: адрес подписчика не лежит в журнале дольше."""
    stamp = "%Y-%m-%dT%H:%M:%S+03:00"
    target = paths.state / "log"
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    edge = moscow(now - LOG_DAYS * 24 * 3600, stamp)
    kept = [line for line in lines if _logged_at(line) >= edge]
    kept.append(json.dumps({"at": moscow(now, stamp), **entry}, ensure_ascii=False))
    write_atomic(target, ("\n".join(kept) + "\n").encode("utf-8"), 0o600)


def settings(paths: Paths) -> dict:
    mail = read_json(paths.config / "mail.json")
    if not all(mail.get(key) for key in ("host", "user", "password", "from")):
        raise GatewayError("настройки почты не прочитались, запустите deploy/setup-radar.sh")
    return mail


def subscribers(paths: Paths) -> list[tuple[str, str]]:
    """Подтвержденные подписчики: адрес и личный ключ отписки. Первыми идут те, кто подписался раньше."""
    source = paths.site / "subscribers.json"
    if not source.exists():
        return []
    try:
        items = json.loads(source.read_text(encoding="utf-8"))["items"]
        confirmed = sorted((item for item in items if item.get("status") == "confirmed"), key=lambda item: str(item.get("confirmedAt", "")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise GatewayError("список подписчиков не прочитался: файл сайта поврежден или закрыт для шлюза") from error
    people, seen = [], set()
    for item in confirmed:
        address, key = str(item.get("email", "")).strip().lower(), str(item.get("key", ""))
        if EMAIL.fullmatch(address) and KEY.fullmatch(key) and address not in seen:
            seen.add(address)
            people.append((address, key))
    return people


# ---------- пауза и суточный счет ----------

def pause_left(paths: Paths, now: float) -> str:
    """Пусто, если к почте можно обращаться. Иначе - до какого времени пауза и почему."""
    pause = read_json(paths.state / "pause")
    if float(pause.get("until", 0)) <= now:
        return ""
    return f"почта на паузе до {moscow(float(pause['until']))} по Москве: {pause.get('why', '')}"


def set_pause(paths: Paths, now: float, seconds: int, why: str) -> None:
    if seconds > 0:
        write_atomic(paths.state / "pause", json.dumps({"until": now + seconds, "why": why}, ensure_ascii=False).encode(), 0o600)
        log(paths, now, action="pause", seconds=seconds, why=why)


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
    except (UnicodeDecodeError, ValueError) as error:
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


def message(mail: dict, subject: str, text: str, page: str = "", *, to: str = "", unsubscribe: str = "") -> EmailMessage:
    """Письмо выпуска идет скрытой копией: в поле "Кому" стоит отправитель, адрес подписчика шлюз
    называет почтовому серверу отдельно. Письмо подтверждения адресовано самому человеку."""
    msg = EmailMessage()
    msg["From"] = formataddr((mail.get("name") or "", mail["from"]))
    msg["To"] = to or mail["from"]
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=mail["from"].rsplit("@", 1)[1])
    if unsubscribe:
        # Почтовые службы показывают по этим заголовкам свою кнопку отписки: она отписывает без перехода на сайт.
        msg["List-Unsubscribe"] = f"<{unsubscribe}>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        msg["List-Id"] = "<digest.nowater.tech>"
        msg["Precedence"] = "bulk"
    msg.set_content(text)
    if page:
        msg.add_alternative(page, subtype="html")
    return msg


CONFIRM_SUBJECT = "Подтвердите подписку на Дайджест ИИ"
CONFIRM_TEXT = """Здравствуйте!

Этот адрес указали в форме подписки на "Дайджест ИИ" на сайте nowater.tech. Дайджест - письмо раз в неделю о новых возможностях нейросетей.

Подписка начнет действовать после подтверждения по ссылке:
{link}

Ссылка действует 7 дней. Если адрес оставили не вы, ничего делать не нужно: без подтверждения письма приходить не будут.

Виктория Уткина
NOWATER.TECH
"""
_FONT = "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Helvetica Neue',Helvetica,Arial,sans-serif;color:#EEF2F8;"
CONFIRM_HTML = (
    '<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
    '<meta name="color-scheme" content="dark"><title>{subject}</title></head>'
    '<body style="margin:0;padding:0;background-color:#131417;">'
    '<table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%"><tr>'
    '<td align="center" bgcolor="#131417" style="background-color:#131417;padding:32px 24px 48px 24px;">'
    '<table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="max-width:552px;"><tr><td align="left">'
    '<p style="margin:0;' + _FONT + 'font-size:13px;line-height:18px;font-weight:700;letter-spacing:0.02em;">NOWATER.TECH</p>'
    '<p style="margin:40px 0 0 0;' + _FONT + 'font-size:26px;line-height:33px;font-weight:700;">Подтверждение подписки на&nbsp;Дайджест&nbsp;ИИ</p>'
    '<p style="margin:16px 0 0 0;' + _FONT + 'font-size:17px;line-height:27px;">Этот адрес указали в&nbsp;форме подписки на&nbsp;сайте nowater.tech. '
    'Дайджест&nbsp;- письмо раз в&nbsp;неделю о&nbsp;новых возможностях нейросетей.</p>'
    '<table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="margin-top:32px;"><tr>'
    '<td align="center" bgcolor="#E4A9CE" style="background-color:#E4A9CE;">'
    '<a href="{link}" target="_blank" style="display:block;padding:19px 20px;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Helvetica,Arial,sans-serif;'
    'font-size:17px;line-height:22px;font-weight:700;color:#131417;text-decoration:none;">Подтвердить подписку &rarr;</a></td></tr></table>'
    '<p style="margin:32px 0 0 0;' + _FONT + 'font-size:17px;line-height:27px;">Ссылка действует 7&nbsp;дней. Если адрес оставили не&nbsp;вы, '
    'ничего делать не&nbsp;нужно: без&nbsp;подтверждения письма приходить не&nbsp;будут.</p>'
    '<p style="margin:40px 0 0 0;' + _FONT + 'font-size:13px;line-height:18px;font-weight:700;">Виктория Уткина</p>'
    '<p style="margin:2px 0 0 0;' + _FONT + 'font-size:13px;line-height:18px;">NOWATER.TECH</p>'
    "</td></tr></table></td></tr></table></body></html>"
)


def confirmation(mail: dict, to: str, key: str) -> EmailMessage:
    """Текст письма подтверждения задан здесь целиком: сайт передает шлюзу только адрес и ключ."""
    link = f"{CONFIRM}?k={key}"
    page = CONFIRM_HTML.replace("{subject}", html.escape(CONFIRM_SUBJECT)).replace("{link}", link)
    return message(mail, CONFIRM_SUBJECT, CONFIRM_TEXT.format(link=link), page, to=to)


# ---------- учет отправки выпуска ----------

DONE = ("sent", "sending", "refused")  # этим адресам письмо выпуска больше не отправляется


def ledger(paths: Paths, number: str) -> dict[str, str]:
    """Что известно о каждом адресе выпуска: последняя запись важнее. sending без продолжения -
    отправка оборвалась, и неизвестно, ушло ли письмо."""
    state: dict[str, str] = {}
    try:
        lines = paths.mark(number, "ledger").read_text(encoding="utf-8").splitlines()
    except OSError:
        return state
    for line in lines:
        try:
            entry = json.loads(line)
            state[entry["a"]] = entry["s"]
        except (ValueError, KeyError, TypeError):
            continue
    return state


def record(paths: Paths, number: str, address: str, status: str) -> None:
    """Запись ложится на диск до разговора с почтовым сервером: после сбоя шлюз знает, кому письмо могло уйти."""
    target = paths.mark(number, "ledger")
    descriptor = os.open(target, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"a": address, "s": status}, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def count(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    return f"{n} {few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many}"


def deliver(paths: Paths, number: str, data: dict, digest: str, mail: dict, mailer: Mailer, now: Callable[[], float]) -> str:
    people = subscribers(paths)
    before = ledger(paths, number)
    todo = [(a, k) for a, k in people if before.get(a) not in DONE]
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
                record(paths, number, address, "sending")
                try:
                    server.send(message(mail, data["subject"], data["text"].replace(UNSUBSCRIBE, link),
                                        data["html"].replace(UNSUBSCRIBE, link), unsubscribe=link), address)
                except Refused as error:
                    if 400 <= error.code < 500:
                        record(paths, number, address, "failed")
                        raise NotSent(f"почтовый сервер временно не принимает письма: {error.reply}", PAUSE_TEMPORARY) from error
                    record(paths, number, address, "refused")
                    refused[address] = error.reply
                    streak += 1
                    if streak >= 3:
                        raise NotSent("почтовый сервер отказал трем адресам подряд: похоже на ограничение рассылки", PAUSE_REFUSED) from error
                    continue
                except NotSent:
                    record(paths, number, address, "failed")
                    raise
                record(paths, number, address, "sent")
                spend(paths, now(), "issue")
                accepted += 1
                streak = 0
        except NotSent as error:
            set_pause(paths, now(), error.pause, str(error))
            problem = error
        except Unclear as error:
            # Запись sending осталась без продолжения: этому адресу письмо выпуска больше не уйдет.
            spend(paths, now(), "issue")
            set_pause(paths, now(), PAUSE_NETWORK, str(error))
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
                server.send(message(mail, f"Дайджест ИИ, выпуск {number}: письмо отправлено подписчикам",
                                    f"{answer[0].upper()}{answer[1:]}.\n\nСтраница выпуска: {URL.format(number)}\n"), mail["from"])
            finally:
                server.close()
        except (GatewayError, Refused):
            pass
    return answer


def outbox(paths: Paths, mailer: Mailer, now: Callable[[], float]) -> str:
    """Письма со ссылкой подтверждения. Сайт кладет в очередь файл с адресом и ключом, текст письма задан здесь."""
    box = paths.site / "outbox"
    files = sorted(box.glob("*.json")) if box.is_dir() else []
    if not files:
        return "очередь подтверждений пуста"
    waiting = pause_left(paths, now())
    if waiting:
        return f"{waiting}. В очереди подтверждений: {len(files)}"
    mail = settings(paths)
    server = None
    sent = dropped = 0
    try:
        for path in files:
            item = read_json(path)
            to, key = str(item.get("to", "")).strip().lower(), str(item.get("key", ""))
            if not EMAIL.fullmatch(to) or not KEY.fullmatch(key) or now() - path.stat().st_mtime > OUTBOX_MAX_AGE:
                path.unlink()
                dropped += 1
                continue
            if spent(paths, now(), "confirm") >= CONFIRM_PER_DAY:
                break
            if server is None:
                server = mailer(mail)
            elif sent:
                time.sleep(BETWEEN)
            try:
                server.send(confirmation(mail, to, key), to)
            except Refused as error:
                if 400 <= error.code < 500:
                    raise NotSent(f"почтовый сервер временно не принимает письма: {error.reply}", PAUSE_TEMPORARY) from error
                path.unlink()
                dropped += 1
                log(paths, now(), action="confirm-refused", address=to, reply=error.reply)
                continue
            except Unclear:
                path.unlink()  # письмо могло уйти: второй раз его не отправляем
                spend(paths, now(), "confirm")
                raise
            path.unlink()
            spend(paths, now(), "confirm")
            sent += 1
    except NotSent as error:
        set_pause(paths, now(), error.pause, str(error))
        raise
    except Unclear as error:
        set_pause(paths, now(), PAUSE_NETWORK, str(error))
        raise
    finally:
        if server:
            server.close()
        if sent or dropped:
            log(paths, now(), action="outbox", sent=sent, dropped=dropped)
    left = len(list(box.glob("*.json")))
    return (f"письма со ссылкой подтверждения: отправлено {sent}, отброшено {dropped}"
            + (f", до завтра ждут {left}: суточный лимит {CONFIRM_PER_DAY}" if left else ""))


def run(command: str, stdin: BinaryIO, paths: Paths, mailer: Mailer = Smtp, now: Callable[[], float] = time.time) -> str:
    words = command.split()
    known = len(words) == 2 and words[0] in ("publish", "test", "send", "status") and NUMBER.fullmatch(words[1])
    if words != ["outbox"] and not known:
        raise GatewayError("команды: publish | test | send | status НОМЕР, например publish 7, и outbox")
    with open(paths.state / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if words == ["outbox"]:
            return outbox(paths, mailer, now)
        action, number = words
        url = URL.format(number)
        sent, started = paths.mark(number, "sent"), paths.mark(number, "ledger")

        if action == "status":
            def when(path: Path) -> str:
                return moscow(path.stat().st_mtime) if path.exists() else "нет"
            done = read_json(sent)
            progress = sum(1 for status in ledger(paths, number).values() if status == "sent")
            return "\n".join([
                f"страница {url}: {when(paths.page(number))}",
                f"контрольная копия: {when(paths.mark(number, 'test'))}",
                f"письмо подписчикам: {when(sent)}" + (f", отправлено {done.get('sent', 0)}" if done else f", в работе, отправлено {progress}" if started.exists() else ""),
                pause_left(paths, now()) or "почта работает",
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
                server.send(message(mail, data["subject"], data["text"], data["html"]), mail["from"])
            except Refused as error:
                raise GatewayError(f"почтовый сервер не принял адрес отправителя: {error.reply}") from error
            except NotSent as error:
                set_pause(paths, now(), error.pause, str(error))
                raise
            finally:
                if server:
                    server.close()
            write_atomic(paths.mark(number, "test"), json.dumps({"sha256": digest, "at": now()}).encode(), 0o600)
            log(paths, now(), action="test", number=number, sha256=digest)
            return f"контрольная копия отправлена на {mail['from']}, подписчикам письмо уйдет не раньше {moscow(max(send_at, now() + HOLD))} по Москве"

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

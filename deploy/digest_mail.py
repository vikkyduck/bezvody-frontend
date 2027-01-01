#!/usr/bin/python3 -I
"""Свой ящик или сервис рассылок для "Дайджеста ИИ": записывает на сервере /etc/nowater-radar/digest-mail.json.

Запускает его deploy/setup-digest.sh --mail от root. Настройки приходят потоком ввода в формате JSON:
в списке команд сервера и в журналах пароля нет. Перед записью шлюз от пользователя radar входит на
почтовый сервер с новыми настройками и спрашивает, примет ли тот письмо от отправителя (команда
mailcheck в deploy/digest_gateway.py). Само письмо не уходит. Если сервер не принял вход или
отправителя, прежние настройки остаются как были.

Пока этого файла нет, дайджест уходит с ящика AI-радара. Вернуться к нему можно, удалив файл на сервере.
"""

from __future__ import annotations

import grp
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

TARGET = Path("/etc/nowater-radar/digest-mail.json")
GATEWAY = "/usr/local/sbin/nowater-digest"
STAGE = re.compile(r"/var/tmp/nowater-digest\.[a-zA-Z0-9]+")
MAX_INPUT = 16 * 1024
# То же правило адреса, что у шлюза (deploy/digest_gateway.py) и у сайта (src/lib/digest.ts).
EMAIL = re.compile(r"[a-z0-9_%+-]+(?:\.[a-z0-9_%+-]+)*@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,24}|xn--[a-z0-9-]{2,59})")
HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")


class Refused(Exception):
    """Настройки не записаны. Текст понятен человеку."""


def _plain(value: object, limit: int) -> bool:
    """Строка для заголовка письма и для входа на сервер: без переводов строк и служебных знаков."""
    return isinstance(value, str) and 0 < len(value) <= limit and not any(ord(char) < 32 or ord(char) == 127 for char in value)


def _address(value: str) -> bool:
    """Правило адреса и длины из RFC 5321, как address_ok у шлюза. Адрес уже приведен к строчным буквам."""
    return len(value) <= 254 and len(value.partition("@")[0]) <= 64 and bool(EMAIL.fullmatch(value))


def settings(raw: str) -> dict:
    """Настройки из потока ввода. В файл идут только известные поля, адреса приведены к строчным буквам.
    reply_to и copy записываются, только если отличаются от адреса отправителя. contact - личный ящик автора,
    который называет приветственное письмо: он записывается, если назван."""
    try:
        data = json.loads(raw)
    except ValueError as error:
        raise Refused("настройки почты не прочитались") from error
    if not isinstance(data, dict):
        raise Refused("настройки почты не прочитались")

    def text(key: str) -> str:
        value = data.get(key)
        return value.strip() if isinstance(value, str) else ""

    host, user, sender, name = text("host").lower(), text("user"), text("from").lower(), text("name")
    password = data.get("password")
    port = data.get("port", 465)
    if not HOST.fullmatch(host):
        raise Refused("сервер почты - это имя вида smtp.example.com")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
        raise Refused("порт - это число, обычно 465 или 587")
    if not _plain(user, 254) or not _plain(password, 1024):
        raise Refused("нужны имя пользователя и пароль без переводов строк")
    if not _address(sender):
        raise Refused("адрес отправителя не похож на адрес почты")
    if name and not _plain(name, 80):
        raise Refused("имя отправителя - одна строка до 80 знаков")
    mail = {"host": host, "port": port, "user": user, "password": password, "from": sender, "name": name}
    for key, what in (("reply_to", "адрес для ответов"), ("copy", "адрес контрольной копии")):
        value = text(key).lower()
        if value and value != sender:
            if not _address(value):
                raise Refused(f"{what} не похож на адрес почты")
            mail[key] = value
    contact = text("contact").lower()
    if contact:
        if not _address(contact):
            raise Refused("личный ящик автора не похож на адрес почты")
        mail["contact"] = contact
    return mail


def check(mail: dict) -> None:
    """Шлюз от пользователя radar пробует новые настройки: вход и вопрос о приеме письма. Письмо не уходит."""
    runuser = shutil.which("runuser") or "/usr/sbin/runuser"
    # Окружение свое: команду шлюз берет из слов запуска, а не из переменной SSH_ORIGINAL_COMMAND.
    clean = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}
    try:
        done = subprocess.run([runuser, "-u", "radar", "--", GATEWAY, "mailcheck"], input=json.dumps(mail).encode("utf-8"),
                              capture_output=True, timeout=180, env=clean)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refused(f"проверка почты не запустилась: {type(error).__name__}") from error
    if done.returncode == 0:
        return
    said = (done.stderr or done.stdout).decode("utf-8", "replace").strip()
    if "команды:" in said:
        raise Refused("на сервере прежний шлюз, он не умеет проверять почту. Сначала обновите его: deploy/setup-digest.sh")
    raise Refused(said[len("ошибка: "):] if said.startswith("ошибка: ") else said or "шлюз не ответил на проверку почты")


def write(mail: dict, target: Path, gid: int | None = None) -> None:
    """Файл принадлежит root, шлюз (группа radar) его только читает. Запись через временный файл."""
    temporary = target.with_name(target.name + ".next")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(mail, ensure_ascii=False, indent=1) + "\n")
    if gid is not None:
        os.chown(temporary, 0, gid)
    os.chmod(temporary, 0o640)
    os.replace(temporary, target)


def _radar() -> int:
    try:
        return grp.getgrnam("radar").gr_gid
    except KeyError as error:
        raise Refused("на сервере нет пользователя radar. Сначала deploy/setup-radar.sh") from error


def main(argv: list[str], read: Callable[[int], str] | None = None, target: Path = TARGET,
         verify: Callable[[dict], None] = check, group: Callable[[], int | None] = _radar) -> int:
    stage = argv[1] if len(argv) > 1 else ""
    try:
        if not target.parent.is_dir():
            raise Refused(f"на сервере нет папки {target.parent}. Сначала deploy/setup-radar.sh")
        raw = (read or sys.stdin.read)(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            raise Refused("настройки почты больше 16 КБ")
        mail = settings(raw)
        gid = group()
        verify(mail)
        write(mail, target, gid)
    except Refused as error:
        print(f"Настройки почты дайджеста не менялись: {error}", file=sys.stderr)
        return 1
    finally:
        if STAGE.fullmatch(stage):
            shutil.rmtree(stage, ignore_errors=True)
    print(f"Почта дайджеста записана: {mail['from']} через {mail['host']}:{mail['port']}. Сервер принял вход и адрес отправителя.")
    print(f"Ответы подписчиков идут на {mail.get('reply_to') or mail['from']}, контрольная копия и итог отправки - на {mail.get('copy') or mail['from']}.")
    if mail.get("contact"):
        print(f"Приветственное письмо называет личный ящик автора: {mail['contact']}.")
    else:
        print("Личный ящик автора не назван: абзаца о нем в приветственном письме не будет.")
    print("Если почта дайджеста стояла на паузе после отказа прежнего ящика, снимите ее: deploy/setup-digest.sh --resume")
    print("Проверка шла без письма. Настоящее письмо покажет подписка своим адресом на https://nowater.tech/digest")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

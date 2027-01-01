#!/usr/bin/python3 -I
"""Наблюдатель рассылки "ЖЖ ИИ" на сервере nowater.tech: выпуск из репозитория сайта уходит подписчикам в назначенное время.

Раз в несколько минут смотрит в репозиторий сайта и сам нажимает кнопки шлюза (deploy/digest_gateway.py):

  выпуск появился в ветке digest-issue/N или в main  -> страница публикуется, Виктории уходит контрольная копия.
                                                        Новая правка выпуска - новая контрольная копия.
  наступило время send_at из mail.json                -> письмо уходит подписчикам, каждому один раз.

Выпуск - папка digest/issues/N с готовыми page.html и mail.json из digest/render.py. Наблюдатель ничего
не собирает и не запускает код из репозитория: он только читает два файла и передает их шлюзу.

Согласования нет: это решение Виктории. Остановить выпуск до отправки можно так: закрыть его запрос на
слияние без слияния или удалить ветку digest-issue/N. Перед отправкой выпуска из ветки наблюдатель
спрашивает у GitHub состояние запроса. Не узнал - отправка ждет следующего захода.
Остальные правила держит шлюз: письмо совпадает с контрольной копией, от копии до отправки не меньше
30 минут, каждому адресу один раз, выпуск старше 3 суток не отправляется.

Работает от пользователя radar, ставится deploy/setup-digest.sh. Пароля почты и адресов не видит.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

NUMBER = re.compile(r"[1-9]\d{0,3}")
REMOTE = "https://github.com/vikkyduck/bezvody-frontend"
REPO = Path(os.environ.get("DIGEST_REPO", "/var/lib/nowater-digest/repo"))
STATE = Path(os.environ.get("DIGEST_STATE", "/var/lib/nowater-digest/state"))
GATEWAY = os.environ.get("DIGEST_GATEWAY", "/usr/local/sbin/nowater-digest")
# Запросы на слияние ветки выпуска: открытый список GitHub, без ключа. На место {} встает номер выпуска.
PULLS = os.environ.get("DIGEST_PULLS", "https://api.github.com/repos/vikkyduck/bezvody-frontend/pulls"
                                       "?state=all&per_page=30&head=vikkyduck:digest-issue/{}")
FRESH = 3 * 24 * 3600   # после send_at выпуск отправляется еще трое суток: столько же держит шлюз
AHEAD = 8 * 24 * 3600   # выпуск с датой отправки дальше недели вперед - ошибка сборки, его не трогаем
HOLD = 30 * 60          # от контрольной копии до отправки: столько же держит шлюз
RETRY_AFTER = 30 * 60   # секунд до повтора после отказа шлюза


def git(*args: str, binary: bool = False):
    done = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, timeout=120)
    if done.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout if binary else done.stdout.decode("utf-8")


def fetch() -> None:
    if not (REPO / ".git").exists() and not (REPO / "HEAD").exists():
        REPO.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", str(REPO)], check=True, timeout=60)
        git("remote", "add", "origin", os.environ.get("DIGEST_REMOTE", REMOTE))
    git("fetch", "-q", "--prune", "--depth", "1", "origin",
        "+refs/heads/main:refs/remotes/origin/main", "+refs/heads/digest-issue/*:refs/remotes/origin/digest-issue/*")


def gateway(command: str, data: bytes = b"") -> tuple[bool, str]:
    done = subprocess.run([GATEWAY], input=data, capture_output=True, timeout=1800, env={**os.environ, "SSH_ORIGINAL_COMMAND": command})
    return done.returncode == 0, (done.stdout + done.stderr).decode("utf-8", "replace").strip()


def issue(ref: str, number: str) -> tuple[bytes, bytes] | None:
    try:
        return (git("show", f"{ref}:digest/issues/{number}/page.html", binary=True),
                git("show", f"{ref}:digest/issues/{number}/mail.json", binary=True))
    except RuntimeError:
        return None


def fingerprint(page: bytes, mail: bytes) -> str:
    """Отпечаток выпуска: письмо и страница вместе. Правка только страницы тоже новая версия."""
    return hashlib.sha256(hashlib.sha256(mail).digest() + hashlib.sha256(page).digest()).hexdigest()


def send_time(mail: bytes) -> float:
    moment = dt.datetime.fromisoformat(json.loads(mail.decode("utf-8"))["send_at"])
    if moment.tzinfo is None:
        raise ValueError("в send_at нет часового пояса")
    return moment.timestamp()


def mark(number: str, kind: str) -> Path:
    return STATE / f"{number}.{kind}"


def note(number: str, line: str) -> None:
    """Строка в журнал. Тот же ответ шлюза подряд не повторяется: пауза почты и суточный лимит дают его много раз."""
    last = mark(number, "said")
    if last.exists() and last.read_text(encoding="utf-8") == line:
        return
    last.write_text(line, encoding="utf-8")
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"{stamp} {number}: {line}")
    with open(STATE / "watch.log", "a", encoding="utf-8") as handle:
        handle.write(f"{stamp} {number}: {line}\n")


def waiting(number: str, what: str, now: float) -> bool:
    """Это действие недавно не удалось: повтор не раньше чем через RETRY_AFTER. Отметку снимает повторная установка."""
    failed = mark(number, "failed")
    if not failed.exists():
        return False
    told, _, since = failed.read_text(encoding="utf-8").rpartition(" ")
    return told == what and now - float(since or 0) < RETRY_AFTER


def call(number: str, command: str, data: bytes, what: str, now: float) -> bool:
    ok, answer = gateway(f"{command} {number}", data)
    note(number, f"{command} - {answer}")
    if not ok:
        mark(number, "failed").write_text(f"{what} {now}", encoding="utf-8")
    return ok


def stopped(number: str) -> bool:
    """Запрос на слияние ветки выпуска закрыт без слияния: так Виктория останавливает отправку.
    Если узнать состояние не удалось, отправка ждет: задержка лучше письма, которое остановили."""
    try:
        request = urllib.request.Request(PULLS.format(number), headers={"Accept": "application/vnd.github+json", "User-Agent": "nowater-digest-watch"})
        with urllib.request.urlopen(request, timeout=30) as answer:
            pulls = json.load(answer)
        states = [(pull["state"], bool(pull.get("merged_at"))) for pull in pulls]
    except (OSError, ValueError, KeyError, TypeError) as error:
        note(number, f"отправка отложена - не удалось узнать состояние запроса на слияние: {error}")
        return True
    if states and all(state == "closed" and not merged for state, merged in states):
        note(number, "отправка остановлена - запрос на слияние закрыт без слияния")
        return True
    return False


def handle(number: str, page: bytes, mail: bytes, now: float, draft: bool = False) -> None:
    at = send_time(mail)
    if now > at + FRESH or at > now + AHEAD:
        return
    version = fingerprint(page, mail)
    seen, _, since = (mark(number, "copy").read_text(encoding="utf-8") if mark(number, "copy").exists() else "").partition(" ")
    if seen != version:
        # Новая версия выпуска: страница и контрольная копия. Отсчет получаса до отправки начинается заново.
        if not waiting(number, "copy:" + version, now) and call(number, "publish", page, "copy:" + version, now) \
                and call(number, "test", mail, "copy:" + version, now):
            mark(number, "copy").write_text(f"{version} {now}", encoding="utf-8")
        return
    if now >= at and now >= float(since or 0) + HOLD and not waiting(number, "send:" + version, now):
        if draft and stopped(number):
            return
        call(number, "send", mail, "send:" + version, now)


def step(now: float) -> None:
    refs = git("for-each-ref", "--format=%(refname)", "refs/remotes/origin").split()
    drafts = {ref.rsplit("/", 1)[1]: ref for ref in refs if "/digest-issue/" in ref and NUMBER.fullmatch(ref.rsplit("/", 1)[1])}
    try:
        listed = git("ls-tree", "--name-only", "refs/remotes/origin/main", "digest/issues/").split()
    except RuntimeError:
        listed = []
    merged = {path.rsplit("/", 1)[-1] for path in listed if NUMBER.fullmatch(path.rsplit("/", 1)[-1])}
    for number in sorted(set(drafts) | merged, key=int):
        if mark(number, "sent").exists():
            continue
        try:  # сломанный выпуск не останавливает остальные
            # Ветка важнее main: в ней может лежать правка выпуска, который уже влит.
            draft = issue(drafts[number], number) if number in drafts else None
            found = draft or issue("refs/remotes/origin/main", number)
            if found:
                handle(number, *found, now, draft=draft is not None)
        except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            note(number, f"ошибка - {error}")


def main() -> int:
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "watch.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0
        try:
            fetch()
            step(time.time())
        except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            note("наблюдатель", f"ошибка - {error}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

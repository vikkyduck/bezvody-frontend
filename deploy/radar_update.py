#!/usr/bin/python3 -I
"""Обновление шлюза и наблюдателя AI-радара на сервере nowater.tech из ветки main.

Запускается от root перед каждым запуском наблюдателя (раз в 5 минут), ставится
deploy/setup-radar-watch.sh. Порядок:

  1. берет свежую main из репозитория сайта
  2. сверяет deploy/radar_gateway.py и deploy/radar_watch.py из main с файлами на сервере.
     Совпадают - больше ничего не делает и ничего не пишет в журнал
  3. отличаются - разворачивает main во временную папку и запускает тесты репозитория:
     python3 -m unittest discover -s tests -p 'test_*.py'
  4. тесты прошли - ставит новые файлы. Не прошли - на сервере остается прежний код, а эта же
     main второй раз не проверяется: нужна новая правка в main

Тесты - это код из репозитория, поэтому они идут в отдельной изолированной среде: под временным
пользователем без прав, без сети и без записи на диск. Пароль почты и список адресатов такому
пользователю не видны.

Чего программа не обновляет: саму себя, настройку nginx, расписание запуска, почту и адресатов.
Это по-прежнему ставит deploy/setup-radar.sh с Mac.

  nowater-radar-update           обычный запуск
  nowater-radar-update --check   только проверить, что тесты main проходят на этом сервере

Журнал: /var/lib/nowater-radar/update/log.
Выключить: touch /etc/nowater-radar/no-auto-update на сервере. Включить: убрать этот файл.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

REMOTE = "https://github.com/vikkyduck/bezvody-frontend"
TESTS = ["python3", "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"]
TESTS_TIMEOUT = 600


@dataclass(frozen=True)
class Paths:
    home: Path = Path("/var/lib/nowater-radar/update")
    remote: str = REMOTE
    # Общий замок выкладок NOWATER: пока идет установка с Mac, обновление не вмешивается.
    lock: Path = Path("/var/lock/nowater-branding-maintenance.lock")
    # Выключатель: пока этот файл есть, обновление из main не работает.
    off: Path = Path("/etc/nowater-radar/no-auto-update")
    # Файл в репозитории -> где он стоит на сервере.
    targets: dict = field(default_factory=lambda: {
        "deploy/radar_gateway.py": Path("/usr/local/sbin/nowater-radar"),
        "deploy/radar_watch.py": Path("/usr/local/sbin/nowater-radar-watch"),
    })

    @property
    def repo(self) -> Path:
        return self.home / "repo"

    @property
    def checkout(self) -> Path:
        return self.home / "checkout"


Tests = Callable[[Path], "tuple[bool, str]"]


def sandboxed_tests(folder: Path) -> tuple[bool, str]:
    """Тесты под временным пользователем без прав: без сети, диск только для чтения, своя папка /tmp."""
    command = [
        "systemd-run", "--wait", "--collect", "--quiet", "--pipe",
        "-p", "DynamicUser=yes", "-p", "PrivateNetwork=yes", "-p", "ProtectSystem=strict",
        "-p", "ProtectHome=yes", "-p", "PrivateTmp=yes", "-p", "NoNewPrivileges=yes",
        "-p", "InaccessiblePaths=-/etc/nowater-radar", "-p", "InaccessiblePaths=-/var/lib/nowater-radar/state",
        "-p", f"RuntimeMaxSec={TESTS_TIMEOUT}", "-p", f"WorkingDirectory={folder}",
        "-E", "HOME=/tmp", "-E", "LANG=C.UTF-8", "-E", "PYTHONDONTWRITEBYTECODE=1",
        *TESTS,
    ]
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=TESTS_TIMEOUT + 60)
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"тесты не запустились: {error}"
    return done.returncode == 0, done.stdout.decode("utf-8", "replace")


def git(paths: Paths, *args: str) -> bytes:
    done = subprocess.run(["git", "-C", str(paths.repo), *args], capture_output=True, timeout=120)
    if done.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def fetch(paths: Paths) -> str:
    """Свежая main в собственной копии репозитория. Возвращает номер коммита."""
    if not (paths.repo / "HEAD").exists():
        paths.repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", str(paths.repo)], check=True, timeout=60)
        git(paths, "remote", "add", "origin", paths.remote)
    git(paths, "fetch", "-q", "--depth", "1", "origin", "+refs/heads/main:refs/remotes/origin/main")
    return git(paths, "rev-parse", "refs/remotes/origin/main").decode().strip()


def unpack(paths: Paths, commit: str) -> None:
    """Разворачивает коммит в пустую папку: ее читают тесты."""
    shutil.rmtree(paths.checkout, ignore_errors=True)
    paths.checkout.mkdir(parents=True)
    archive = subprocess.Popen(["git", "-C", str(paths.repo), "archive", commit], stdout=subprocess.PIPE)
    with archive.stdout:
        tar = subprocess.run(["tar", "-x", "--no-same-owner", "-C", str(paths.checkout)], stdin=archive.stdout, timeout=300)
    if archive.wait(timeout=300) or tar.returncode:
        raise RuntimeError("не удалось развернуть main во временную папку")


def version(data: bytes) -> str:
    """То же значение, что строка "версия шлюза" при установке: начало sha256sum файла."""
    return hashlib.sha256(data).hexdigest()[:12]


def note(paths: Paths, line: str) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"{stamp} {line}")
    with open(paths.home / "log", "a", encoding="utf-8") as handle:
        handle.write(f"{stamp} {line}\n")


def install(target: Path, data: bytes) -> None:
    temporary = target.with_name(target.name + ".next")
    with open(temporary, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(temporary, 0o755)
    os.replace(temporary, target)


def tail(text: str, lines: int = 25) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def check(paths: Paths, tests: Tests = sandboxed_tests) -> int:
    """Проверка при установке: проходят ли тесты main на этом сервере. Ничего не ставит."""
    commit = fetch(paths)
    try:
        unpack(paths, commit)
        ok, output = tests(paths.checkout)
    finally:
        shutil.rmtree(paths.checkout, ignore_errors=True)
    if ok:
        print("самообновление: тесты main на сервере проходят, шлюз будет обновляться сам после слияния в main")
        return 0
    print("самообновление не заработает: тесты main на сервере не проходят. Шлюз по-прежнему обновляется с Mac.\n" + tail(output))
    return 1


def run(paths: Paths, tests: Tests = sandboxed_tests) -> int:
    if paths.off.exists():
        return 0
    paths.home.mkdir(parents=True, exist_ok=True)
    with open(paths.lock, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0  # идет установка с Mac, сверимся в следующий раз
        commit = fetch(paths)
        fresh = {name: git(paths, "show", f"{commit}:{name}") for name in paths.targets}
        for name, target in paths.targets.items():
            if not target.exists():
                raise RuntimeError(f"на сервере нет {target}: сначала deploy/setup-radar.sh с Mac")
        changed = {name: data for name, data in fresh.items() if data != paths.targets[name].read_bytes()}
        if not changed:
            return 0
        failed = paths.home / "failed"
        if failed.exists() and failed.read_text().strip() == commit:
            return 0  # тесты этой main уже не прошли, ждем новую правку
        names = ", ".join(f"{name} {version(paths.targets[name].read_bytes())} -> {version(data)}" for name, data in changed.items())
        try:
            unpack(paths, commit)
            ok, output = tests(paths.checkout)
        finally:
            shutil.rmtree(paths.checkout, ignore_errors=True)
        if not ok:
            failed.write_text(commit + "\n")
            note(paths, f"main {commit[:12]}: тесты не прошли, на сервере остался прежний код ({names}). "
                        f"Нужна новая правка в main.\n{tail(output)}")
            return 1
        for name, data in changed.items():
            install(paths.targets[name], data)
        failed.unlink(missing_ok=True)
        note(paths, f"main {commit[:12]}: тесты прошли, обновлено: {names}")
    return 0


def main() -> int:
    os.umask(0o022)
    try:
        if sys.argv[1:] == ["--check"]:
            return check(Paths())
        if sys.argv[1:]:
            print("Запуск: nowater-radar-update [--check]", file=sys.stderr)
            return 2
        return run(Paths())
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"ошибка обновления шлюза: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

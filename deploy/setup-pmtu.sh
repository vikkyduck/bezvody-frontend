#!/usr/bin/env bash
#
# Один раз с Mac: сервер nowater.tech начинает отправлять ответы небольшими пакетами.
#
# Зачем. 15.12.2026 сайт перестал открываться с домашнего компьютера Виктории: соединение устанавливалось,
# а шифрование зависало. Замеры из 50 российских сетей показали причину: короткий ответ сервера доходит везде,
# а ответ крупнее одного пакета не доходит примерно до каждой двадцатой домашней сети, даже без шифрования.
# В таких сетях на пути есть участок, куда пакет полного размера не проходит, а сервер об этом не узнает.
# После настройки сервер начинает с небольших пакетов и сам проверяет, проходят ли крупные.
#
#   deploy/setup-pmtu.sh           - включить (повторный запуск безопасен)
#   deploy/setup-pmtu.sh --status  - показать текущие значения, ничего не меняя
#   deploy/setup-pmtu.sh --off     - вернуть прежние значения
#
# На сервере появляется один файл /etc/sysctl.d/60-nowater-pmtu.conf, что в нем - deploy/server-pmtu.sh.
# Сайт, nginx и рассылка не перезапускаются.
#
# Если напрямую до сервера не достучаться, скрипт сам пробует запасной путь через BV_JUMP
# (по умолчанию root@206.189.181.64, как в остальных скриптах deploy).

set -Eeuo pipefail
cd "$(dirname "$0")/.."

SERVER="${BV_SERVER:-root@5.129.198.180}"
JUMP="${BV_JUMP:-root@206.189.181.64}"
[[ "$SERVER" =~ ^[a-zA-Z0-9_.@-]+$ && "$JUMP" =~ ^[a-zA-Z0-9_.@:-]+$ ]] || { echo 'Странный адрес сервера' >&2; exit 2; }

case "${1:-}" in
  '') mode=on ;;
  --off) mode=off ;;
  --status) mode=status ;;
  *) echo 'Запуск: deploy/setup-pmtu.sh [--status|--off]' >&2; exit 2 ;;
esac

if [[ $mode != status ]]; then
  echo '==> [1/3] Проверяю ветку'
  branch=$(git rev-parse --abbrev-ref HEAD)
  if [[ "$branch" != main ]]; then
    echo "Сейчас ветка $branch. На сервер ставим только то, что влито в main: git checkout main && git pull" >&2
    exit 1
  fi
  if ! git diff --quiet HEAD -- deploy/setup-pmtu.sh deploy/server-pmtu.sh; then
    echo 'В скриптах есть незакоммиченные правки. Сначала коммит и влить в main.' >&2
    exit 1
  fi
fi

echo '==> [2/3] Подключаюсь к серверу nowater.tech'
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=15)
if [[ -n "${BV_JUMP:-}" ]]; then
  SSH+=(-J "$JUMP")
  echo "    через $JUMP"
elif ! direct_error=$("${SSH[@]}" "$SERVER" true 2>&1); then
  echo "    напрямую не получилось, пробую через $JUMP"
  SSH+=(-J "$JUMP")
  if ! jump_error=$("${SSH[@]}" "$SERVER" true 2>&1); then
    echo 'До сервера не достучаться ни напрямую, ни через запасной путь. Пришлите этот вывод в чат.' >&2
    echo "    напрямую: ${direct_error:-без сообщения}" >&2
    echo "    запасной путь: ${jump_error:-без сообщения}" >&2
    exit 1
  fi
fi
"${SSH[@]}" "$SERVER" bash -s -- "$mode" < deploy/server-pmtu.sh | sed 's/^/    /'

echo '==> [3/3] Проверяю, открывается ли сайт с этого компьютера'
code=$(curl -sS --connect-timeout 15 -m 25 -o /dev/null -w '%{http_code}' https://nowater.tech/ 2>/dev/null || true)
if [[ "$code" == 200 ]]; then
  echo '    открывается: код 200'
else
  echo "    пока не открывается (код ${code:-нет ответа}). Пришлите этот вывод в чат."
fi

#!/usr/bin/env bash
#
# Один раз с Mac: ставит на сервер nowater.tech рассылку "Дайджест ИИ".
#   шлюз deploy/digest_gateway.py        -> /usr/local/sbin/nowater-digest
#   наблюдатель deploy/digest_watch.py   -> /usr/local/sbin/nowater-digest-watch, раз в 5 минут
#   очередь писем подтверждения подписки -> раз в минуту
#   сроки хранения адресов               -> раз в час, и при остановленной рассылке тоже
#   папка подписчиков для сайта          -> /var/lib/nowater-digest/site
#   адрес выпусков                       -> https://nowater.tech/digest/N
#
#   deploy/setup-digest.sh            - поставить или обновить
#   deploy/setup-digest.sh --off      - остановить рассылку: выпуски и письма подтверждения не уходят,
#                                       запуск, который уже идет, обрывается на текущем письме
#   deploy/setup-digest.sh --resume   - снять паузы почты после исправления причины отказа
#   deploy/setup-digest.sh --mail     - свой отправитель дайджеста, Yandex Cloud Postbox или отдельный ящик:
#                                       скрипт спрашивает сервер, вход и адреса, сервер проверяет их без письма
#                                       и записывает /etc/nowater-radar/digest-mail.json. Там же лежит личный
#                                       ящик автора, который называет приветственное письмо
#
# Пока --mail не запускали, дайджест уходит с того же ящика, что AI-радар (deploy/setup-radar.sh).
# Обычная установка почту не трогает. Сайт с формой подписки выкатывает ./deploy.sh.
# Порядок работы - digest/README.md.
#
# Если прямой маршрут до сервера не работает: BV_JUMP=root@206.189.181.64 deploy/setup-digest.sh

set -Eeuo pipefail
cd "$(dirname "$0")/.."

SERVER="${BV_SERVER:-root@5.129.198.180}"
[[ "$SERVER" =~ ^[a-zA-Z0-9_.@-]+$ ]] || { echo 'Странный адрес сервера' >&2; exit 2; }
SSH=(ssh -o BatchMode=yes)
SCP=(scp -q -o BatchMode=yes)
if [[ -n "${BV_JUMP:-}" ]]; then
  [[ "$BV_JUMP" =~ ^[a-zA-Z0-9_.@:-]+$ ]] || exit 2
  SSH+=(-J "$BV_JUMP"); SCP+=(-J "$BV_JUMP")
fi

case "${1:-}" in
  --off)
    # Сначала таймеры, чтобы не начался новый запуск. Потом сами службы: отключение таймера не трогает запуск,
    # который уже идет, а он может отправлять письма еще несколько минут. stop завершает и наблюдателя, и шлюз,
    # запущенный им. Адресу, на котором отправка оборвалась, письмо выпуска второй раз не уйдет.
    # Таймер сроков хранения остается включенным: он писем не отправляет, а сроки названы в политике.
    "${SSH[@]}" "$SERVER" 'systemctl disable --now nowater-digest-watch.timer nowater-digest-outbox.timer && systemctl stop nowater-digest-watch.service nowater-digest-outbox.service && echo "Рассылка дайджеста остановлена."'
    exit 0 ;;
  --resume)
    # Обе паузы шлюза, память очереди подтверждений о заявках с отказом и отметки наблюдателя о неудачных попытках.
    "${SSH[@]}" "$SERVER" 'rm -f /var/lib/nowater-digest/state/pause /var/lib/nowater-digest/state/outbox-pause /var/lib/nowater-digest/state/outbox-refused /var/lib/nowater-digest/state/*.failed && echo "Паузы почты сняты."'
    exit 0 ;;
  ''|--mail) ;;
  *) echo 'Запуск: deploy/setup-digest.sh [--off | --resume | --mail]' >&2; exit 2 ;;
esac

echo '==> [1/3] Проверяю ветку'
branch=$(git rev-parse --abbrev-ref HEAD)
if [[ "$branch" != main ]]; then
  echo "Сейчас ветка $branch. На сервер ставим только то, что влито в main: git checkout main && git pull" >&2
  exit 1
fi
if ! git diff --quiet HEAD -- deploy/digest_gateway.py deploy/digest_watch.py deploy/digest_mail.py deploy/nginx-nowater-ai-radar.conf deploy/setup-digest.sh; then
  echo 'В рассылке дайджеста есть незакоммиченные правки. Сначала коммит и влить в main.' >&2
  exit 1
fi

if [[ "${1:-}" == --mail ]]; then
  echo '==> [2/3] Свой отправитель дайджеста: Yandex Cloud Postbox или отдельный ящик'
  echo 'Ключ или пароль вводите сами: он не отображается, в репозиторий и в журналы не попадает.'
  echo 'Пустой ключ или пароль - ничего не менять.'
  read -rp 'Сервер почты [postbox.cloud.yandex.net]: ' mail_host; mail_host=${mail_host:-postbox.cloud.yandex.net}
  read -rp 'Порт [465]: ' mail_port; mail_port=${mail_port:-465}
  [[ "$mail_port" =~ ^[0-9]{1,5}$ ]] || { echo 'Порт - это число, обычно 465 или 587' >&2; exit 1; }
  read -rp 'Имя пользователя (у Postbox - идентификатор API-ключа, у ящика - полный адрес): ' mail_user
  if [[ "$mail_user" == *@* ]]; then
    read -rp "Адрес отправителя [$mail_user]: " mail_from; mail_from=${mail_from:-$mail_user}
    read -rp 'Имя отправителя [Виктория Уткина]: ' mail_name; mail_name=${mail_name:-Виктория Уткина}
    read -rp 'Адрес для ответов подписчиков [адрес отправителя]: ' mail_reply
    read -rp 'Адрес для контрольной копии и итога отправки [адрес отправителя]: ' mail_copy
    mail_contact=${mail_reply:-$mail_from}
  else
    # У сервиса имя для входа - не адрес, а у адреса отправителя на поддомене обычно нет своего ящика.
    # Контрольная копия заменяет согласование выпуска, поэтому ее адрес здесь называют явно.
    not_named='не назван: настройки почты дайджеста не менялись.'
    read -rp 'Адрес отправителя на своем домене, например digest@news.nowater.tech: ' mail_from
    [[ -n "$mail_from" ]] || { echo "Адрес отправителя $not_named" >&2; exit 1; }
    read -rp 'Имя отправителя [Виктория Уткина]: ' mail_name; mail_name=${mail_name:-Виктория Уткина}
    read -rp 'Адрес для ответов подписчиков (ящик, который вы читаете): ' mail_reply
    [[ -n "$mail_reply" ]] || { echo "Адрес для ответов $not_named" >&2; exit 1; }
    read -rp 'Адрес для контрольной копии и итога отправки (ящик, который вы читаете): ' mail_copy
    [[ -n "$mail_copy" ]] || { echo "Адрес контрольной копии $not_named" >&2; exit 1; }
    mail_contact=$mail_reply
  fi
  # Личный ящик автора называет приветственное письмо. В репозитории его нет: он хранится только в настройках на сервере.
  read -rp "Личный ящик автора для писем читателей, его называет приветственное письмо [$mail_contact]: " typed_contact
  mail_contact=${typed_contact:-$mail_contact}
  printf 'Секретная часть API-ключа или пароль приложения (не отображается): '; read -rs mail_pass; echo
  if [[ -z "$mail_pass" ]]; then
    echo 'Ключ или пароль пустой: настройки почты дайджеста не менялись.'
    exit 0
  fi
  # Пароль идет только потоком ввода: в списке команд и в журналах его нет ни на Mac, ни на сервере.
  payload=$(printf '%s\n' "$mail_pass" | HOST_="$mail_host" PORT_="$mail_port" USER_="$mail_user" FROM_="$mail_from" \
    NAME_="$mail_name" REPLY_="$mail_reply" COPY_="$mail_copy" CONTACT_="$mail_contact" python3 -c '
import json, os, sys
password = sys.stdin.readline().rstrip("\n").rstrip("\r")
print(json.dumps({"host": os.environ["HOST_"], "port": int(os.environ["PORT_"]), "user": os.environ["USER_"], "password": password,
                  "from": os.environ["FROM_"], "name": os.environ["NAME_"], "reply_to": os.environ["REPLY_"],
                  "copy": os.environ["COPY_"], "contact": os.environ["CONTACT_"]}, ensure_ascii=False))
')
  unset mail_pass
  stage=$("${SSH[@]}" "$SERVER" 'mktemp -d /var/tmp/nowater-digest.XXXXXXXX')
  [[ "$stage" =~ ^/var/tmp/nowater-digest\.[a-zA-Z0-9]+$ ]] || exit 2
  "${SCP[@]}" deploy/digest_mail.py "$SERVER:$stage/"
  echo '==> [3/3] Сервер проверяет почту без письма и записывает настройки'
  printf '%s\n' "$payload" | "${SSH[@]}" "$SERVER" python3 -I "$stage/digest_mail.py" "$stage"
  unset payload
  exit 0
fi

echo '==> [2/3] Ставлю рассылку на сервер nowater.tech'
local_stage=$(mktemp -d "${TMPDIR:-/tmp}/nowater-digest.XXXXXXXX")
trap 'rm -rf "$local_stage"' EXIT
cp deploy/digest_gateway.py deploy/digest_watch.py deploy/nginx-nowater-ai-radar.conf "$local_stage/"
cat > "$local_stage/apply-digest.sh" <<'REMOTE'
#!/usr/bin/env bash
set -Eeuo pipefail
cd /
stage=${1:?}
[[ "$stage" =~ ^/var/tmp/nowater-digest\.[a-zA-Z0-9]+$ ]] || exit 2
# Общий замок выкладок NOWATER. Настройку nginx меняют еще deploy/setup-radar.sh и deploy/publish-reports.sh,
# а обновление шлюза радара из main (deploy/radar_update.py) берет этот замок раз в 5 минут на несколько секунд.
exec 9>/var/lock/nowater-branding-maintenance.lock
flock -w 60 9 || { echo 'Идет другая выкладка NOWATER, повторите через несколько минут' >&2; exit 1; }

id radar >/dev/null 2>&1 || { echo 'На сервере нет пользователя radar. Сначала deploy/setup-radar.sh' >&2; exit 1; }
id bezvody >/dev/null 2>&1 || { echo 'На сервере нет пользователя bezvody: сайт не установлен' >&2; exit 1; }
[[ -f /etc/nowater-radar/mail.json ]] || { echo 'Нет /etc/nowater-radar/mail.json. Сначала deploy/setup-radar.sh' >&2; exit 1; }
command -v git >/dev/null || { echo 'На сервере нет git: apt-get install -y git' >&2; exit 1; }

for name in gateway watch; do
  target=/usr/local/sbin/nowater-digest
  [[ $name == watch ]] && target=/usr/local/sbin/nowater-digest-watch
  install -o root -g root -m 755 "$stage/digest_$name.py" "$target.next"
  mv -Tf "$target.next" "$target"
done
echo "версия шлюза: $(sha256sum /usr/local/sbin/nowater-digest | cut -c1-12)"

# Папку site ведет сайт (пользователь bezvody), шлюз (radar) ее только читает. Очередь подтверждений
# шлюз разбирает и чистит, поэтому на нее у группы есть запись. Бит setgid отдает новые файлы группе radar.
install -d -o root -g root -m 755 /var/lib/nowater-digest
install -d -o radar -g radar -m 700 /var/lib/nowater-digest/state /var/lib/nowater-digest/repo
install -d -o bezvody -g radar -m 2750 /var/lib/nowater-digest/site
install -d -o bezvody -g radar -m 2770 /var/lib/nowater-digest/site/outbox
mkdir -p /var/www/nowater-reports
install -d -o radar -g radar -m 755 /var/www/nowater-reports/digest

# Адрес выпусков по шаблону. При ошибке nginx или если адрес не открылся - прежняя настройка.
snippet=/etc/nginx/snippets/nowater-ai-radar.conf
[[ -f "$snippet" ]] || { echo "Нет $snippet. Сначала deploy/setup-radar.sh: он подключает адреса отчетов" >&2; exit 1; }
backup=$(mktemp -d /var/backups/nowater-digest-XXXXXXXX)
chmod 700 "$backup"
cp -a "$snippet" "$backup/"
probe=/var/www/nowater-reports/digest/9999.html
restore() {
  rm -f "$probe"
  cp -a "$backup/nowater-ai-radar.conf" "$snippet"
  nginx -t && systemctl reload nginx
  echo "Настройка nginx возвращена. Копия: $backup" >&2
  exit 1
}
install -m 644 "$stage/nginx-nowater-ai-radar.conf" "$snippet.next"
mv -Tf "$snippet.next" "$snippet"
nginx -t || restore
systemctl reload nginx
printf 'digest-probe\n' > "$probe" && chown radar:radar "$probe" && chmod 644 "$probe"
sleep 1
answer=$(curl -sS -D - --resolve nowater.tech:443:127.0.0.1 https://nowater.tech/digest/9999 || true)
rm -f "$probe"
if ! grep -q 'digest-probe' <<<"$answer" || ! grep -qi '^x-robots-tag: noindex' <<<"$answer"; then
  echo 'Адрес выпуска не открылся: похоже, в настройке nowater.tech есть правило, которое его перехватывает.' >&2
  restore
fi
echo "адрес выпусков работает, копия прежней настройки nginx: $backup"

# Сроки хранения, паузы и время отправки шлюз считает по часам сервера. Поэтому службы стартуют после того,
# как часы сверены: time-sync.target. Таймеры с OnCalendar ждут эту цель и без записи.
unit() {  # имя, описание, команда, папки для записи
  cat > "/etc/systemd/system/$1.service" <<UNIT
[Unit]
Description=$2
After=network-online.target time-sync.target
Wants=network-online.target

[Service]
Type=oneshot
User=radar
Group=radar
ExecStart=$3
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=$4
PrivateTmp=true
LogLevelMax=notice
UNIT
}
unit nowater-digest-watch 'Дайджест ИИ NOWATER: выпуск из репозитория уходит подписчикам в назначенное время' \
  /usr/local/sbin/nowater-digest-watch '/var/lib/nowater-digest/repo /var/lib/nowater-digest/state /var/www/nowater-reports/digest'
unit nowater-digest-outbox 'Дайджест ИИ NOWATER: письма со ссылкой подтверждения подписки' \
  '/usr/local/sbin/nowater-digest outbox' '/var/lib/nowater-digest/state /var/lib/nowater-digest/site/outbox'
# Сроки хранения: журнал шлюза, учет отправки, очередь подтверждений. Команда tidy к почтовому серверу не
# обращается, поэтому ее таймер --off не выключает: сроки держатся и при остановленной рассылке.
unit nowater-digest-tidy 'Дайджест ИИ NOWATER: сроки хранения адресов' \
  '/usr/local/sbin/nowater-digest tidy' '/var/lib/nowater-digest/state /var/lib/nowater-digest/site/outbox'
cat > /etc/systemd/system/nowater-digest-watch.timer <<'UNIT'
[Unit]
Description=Дайджест ИИ NOWATER: проверять репозиторий раз в 5 минут

[Timer]
OnCalendar=*:0/5
RandomizedDelaySec=30
Persistent=false

[Install]
WantedBy=timers.target
UNIT
cat > /etc/systemd/system/nowater-digest-outbox.timer <<'UNIT'
[Unit]
Description=Дайджест ИИ NOWATER: разбирать очередь подтверждений раз в минуту

[Timer]
OnCalendar=*:*:00
AccuracySec=5s
Persistent=false

[Install]
WantedBy=timers.target
UNIT
cat > /etc/systemd/system/nowater-digest-tidy.timer <<'UNIT'
[Unit]
Description=Дайджест ИИ NOWATER: проверять сроки хранения раз в час

[Timer]
OnCalendar=hourly
RandomizedDelaySec=120
Persistent=true

[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now nowater-digest-watch.timer nowater-digest-outbox.timer >/dev/null
systemctl enable --now nowater-digest-tidy.timer >/dev/null

# Установку обычно повторяют после исправления: отметки о неудачных попытках снимаются. Паузу почты снимает --resume.
rm -f /var/lib/nowater-digest/state/*.failed
for name in tidy outbox watch; do
  if systemctl start "nowater-digest-$name.service"; then
    echo "первый запуск $name: без ошибок"
  else
    echo "первый запуск $name завершился с ошибкой:" >&2
    journalctl -u "nowater-digest-$name.service" -n 15 --no-pager >&2
    exit 1
  fi
done
systemctl list-timers 'nowater-digest-*' --no-pager | sed -n '1,4p'
tail -n 5 /var/lib/nowater-digest/state/watch.log 2>/dev/null || echo 'журнал наблюдателя пока пуст: свежих выпусков в репозитории нет'
rm -rf "$stage"
REMOTE

stage=$("${SSH[@]}" "$SERVER" 'mktemp -d /var/tmp/nowater-digest.XXXXXXXX')
[[ "$stage" =~ ^/var/tmp/nowater-digest\.[a-zA-Z0-9]+$ ]] || exit 2
"${SCP[@]}" "$local_stage/digest_gateway.py" "$local_stage/digest_watch.py" "$local_stage/nginx-nowater-ai-radar.conf" "$local_stage/apply-digest.sh" "$SERVER:$stage/"
"${SSH[@]}" "$SERVER" bash "$stage/apply-digest.sh" "$stage"

echo '==> [3/3] Готово'
echo "версия шлюза в репозитории: $(shasum -a 256 deploy/digest_gateway.py | cut -c1-12)"
echo 'Наблюдатель смотрит в репозиторий раз в 5 минут. Журнал на сервере: /var/lib/nowater-digest/state/watch.log'
echo 'Форма подписки заработает после выкатки сайта: ./deploy.sh. Порядок работы - digest/README.md.'

# Первичная установка фронтенда на Timeweb VDS

Разово, с локальной машины. Дальше — только `./deploy.sh`.

Сервер: `5.129.198.180` (Timeweb, РФ — контур 152-ФЗ). Там же живут kotu (8091),
leader-navigator (8090), vi-utkina (8092), withoutwater, lunario.

## Что где

| Что | Где |
|---|---|
| Бандл SSR | `/opt/bezvody-front/server/index.mjs` |
| Статика | `/opt/bezvody-front/public/` |
| Сервис | systemd `bezvody-front`, слушает `127.0.0.1:5050` |
| Вход снаружи | nginx, порт **8093** → http://5.129.198.180:8093/ |
| Пользователь | системный `bezvody` (без логина и домашней папки) |

Домена пока нет: вход по порту, как у leader-navigator. Когда появится —
добавить `server_name`, порт 443 и certbot.

## Шаги

```bash
# 1. Пользователь и папка
ssh root@5.129.198.180 'useradd --system --home-dir /opt/bezvody-front --shell /usr/sbin/nologin bezvody; mkdir -p /opt/bezvody-front'

# 2. Юнит systemd
rsync -az deploy/bezvody-front.service root@5.129.198.180:/etc/systemd/system/
ssh root@5.129.198.180 'systemctl daemon-reload && systemctl enable bezvody-front'

# 3. Сайт nginx
rsync -az deploy/nginx-bezvody-front.conf root@5.129.198.180:/etc/nginx/sites-available/bezvody-front
ssh root@5.129.198.180 'ln -sf /etc/nginx/sites-available/bezvody-front /etc/nginx/sites-enabled/ && nginx -t && systemctl reload nginx'

# 4. Порт в firewall (если ещё закрыт)
ssh root@5.129.198.180 'ufw allow 8093/tcp'

# 5. Первый деплой
./deploy.sh
```

`nginx -t` только проверяет конфиг — без `systemctl reload nginx` порт не
откроется, и снаружи будет пустой ответ вместо страницы. Наступали 16.08.2026.

## Проверить и починить

```bash
ssh root@5.129.198.180 'systemctl status bezvody-front --no-pager'
ssh root@5.129.198.180 'journalctl -u bezvody-front -n 50 --no-pager'
ssh root@5.129.198.180 'curl -sS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:5050/'   # сам node
curl -sS -o /dev/null -w "%{http_code}\n" http://5.129.198.180:8093/                        # через nginx
```

## Сайт не открывается в части сетей: соединение есть, шифрование зависает

Признак: в браузере ERR_TIMED_OUT, `curl` пишет "SSL connection timeout", при этом у большинства людей сайт открывается. Наступали 15.12.2026.

Причина: в части сетей на пути к клиенту есть участок, куда пакет полного размера не проходит, а сервер об этом не узнает. Короткий ответ сервера доходит, ответ крупнее одного пакета теряется, даже без шифрования. По замеру 15.12.2026 так было в 2 из 36 домашних и мобильных сетей России.

Лечится один раз, с Mac из ветки main:

```bash
deploy/setup-pmtu.sh
```

Скрипт ставит на сервер две настройки ядра Linux (`deploy/server-pmtu.sh`): сервер начинает с небольших пакетов и сам проверяет, проходят ли крупные. Сайт и nginx не перезапускаются. Посмотреть значения: `deploy/setup-pmtu.sh --status`, вернуть прежние: `deploy/setup-pmtu.sh --off`.

Как проверить со стороны, не трогая сервер: запросить по обычному http адрес длиной около 3000 знаков. Сервер ответит переадресацией на 3 КБ. Если короткий адрес отвечает, а длинный нет, большие пакеты до этой сети не доходят.

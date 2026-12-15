#!/usr/bin/env bash
#
# Выполняется на сервере nowater.tech от root. Запускает его deploy/setup-pmtu.sh, вручную он не нужен.
#
#   bash server-pmtu.sh on      - включить: сервер отправляет ответы небольшими пакетами и сам подбирает размер
#   bash server-pmtu.sh off     - вернуть прежние значения
#   bash server-pmtu.sh status  - показать текущие значения
#
# Настройки ядра Linux:
#   net.ipv4.tcp_mtu_probing = 2  начинать с небольших пакетов и проверять, проходят ли крупные
#   net.ipv4.tcp_base_mss = 1024  размер, с которого сервер начинает
# Действуют на новые соединения сразу, nginx и сайт не перезапускаются.

set -Eeuo pipefail

mode=${1:-status}
dir=${NOWATER_SYSCTL_DIR:-/etc/sysctl.d}
file=$dir/60-nowater-pmtu.conf

now() { echo "tcp_mtu_probing=$(sysctl -n net.ipv4.tcp_mtu_probing) tcp_base_mss=$(sysctl -n net.ipv4.tcp_base_mss)"; }

case "$mode" in
  on)
    if [[ -f $file ]]; then
      before=$(sed -n 's/^# было: //p' "$file")   # повторный запуск не затирает исходные значения
    else
      before=$(now)
    fi
    [[ "$before" =~ ^tcp_mtu_probing=[0-9]+\ tcp_base_mss=[0-9]+$ ]] || { echo "не удалось прочитать прежние значения: $before" >&2; exit 1; }
    cat > "$file.next" <<CONF
# Ставит deploy/setup-pmtu.sh из репозитория сайта. Убрать: deploy/setup-pmtu.sh --off
# Сервер отправляет ответы небольшими пакетами и сам подбирает размер под канал клиента:
# без этого сайт не открывается в сетях, где крупные пакеты теряются по пути.
# было: $before
net.ipv4.tcp_mtu_probing = 2
net.ipv4.tcp_base_mss = 1024
CONF
    mv -f "$file.next" "$file"
    sysctl -q -p "$file"
    echo "включено: $(now), было: $before"
    ;;
  off)
    if [[ ! -f $file ]]; then
      echo "настройка не была включена: $(now)"
      exit 0
    fi
    before=$(sed -n 's/^# было: //p' "$file")
    [[ "$before" =~ ^tcp_mtu_probing=([0-9]+)\ tcp_base_mss=([0-9]+)$ ]] || { echo "в $file нет прежних значений, ничего не меняю" >&2; exit 1; }
    sysctl -q -w "net.ipv4.tcp_mtu_probing=${BASH_REMATCH[1]}" "net.ipv4.tcp_base_mss=${BASH_REMATCH[2]}"
    rm -f "$file"
    echo "выключено: $(now)"
    ;;
  status)
    echo "сейчас: $(now), файл настройки $([[ -f $file ]] && echo есть || echo нет)"
    ;;
  *)
    echo "неизвестная команда: $mode" >&2
    exit 2
    ;;
esac

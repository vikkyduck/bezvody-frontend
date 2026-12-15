#!/usr/bin/env bash
#
# Выполняется на сервере nowater.tech от root. Запускает его deploy/setup-pmtu.sh, вручную он не нужен.
#
#   bash server-pmtu.sh on      - включить: сервер замечает, что крупный пакет не дошел, и переходит на небольшие
#   bash server-pmtu.sh off     - вернуть прежние значения
#   bash server-pmtu.sh status  - показать текущие значения
#
# Настройки ядра Linux:
#   net.ipv4.tcp_mtu_probing = 1  если клиент не подтверждает получение, перейти на небольшие пакеты
#   net.ipv4.tcp_base_mss = 512   небольшой пакет несет 512 байт данных, при новой неудаче - вдвое меньше
#   net.ipv4.tcp_retries1 = 0     переходить через 0,6-0,8 секунды без подтверждения, а не через 3-4
# Действуют на новые соединения сразу, nginx и сайт не перезапускаются.
#
# Что получает клиент, до которого крупные пакеты не доходят (стенд на ядре 6.18 и сеть в Уфе, 15.12.2026):
#   без настроек                        страница не открывается
#   первая версия этого файла           открывается, каждое новое соединение ждет 3-4 секунды
#   (tcp_mtu_probing=2, base_mss=1024)
#   эта версия                          каждое новое соединение ждет 0,6 секунды, если путь пропускает пакеты
#                                       в 576 байт, 1,5 секунды при пределе 500 байт, 3,1 секунды при 300 байт
# Клиентам, до которых крупные пакеты доходят, сервер шлет пакеты полного размера, как и без настроек:
# в режиме 1 ядро трогает только те соединения, где подтверждения перестали приходить.
# Совсем без ожидания не обойтись: первую отправку ядро всегда делает пакетами полного размера и уменьшает их
# только после потери. Убрать ожидание можно, лишь уменьшив пакеты всем посетителям (правило TCPMSS в iptables).

set -Eeuo pipefail

mode=${1:-status}
dir=${NOWATER_SYSCTL_DIR:-/etc/sysctl.d}
file=$dir/60-nowater-pmtu.conf
saved='^tcp_mtu_probing=([0-9]+) tcp_base_mss=([0-9]+)( tcp_retries1=([0-9]+))?$'

now() {
  echo "tcp_mtu_probing=$(sysctl -n net.ipv4.tcp_mtu_probing) tcp_base_mss=$(sysctl -n net.ipv4.tcp_base_mss) tcp_retries1=$(sysctl -n net.ipv4.tcp_retries1)"
}

case "$mode" in
  on)
    if [[ -f $file ]]; then
      before=$(sed -n 's/^# было: //p' "$file")   # повторный запуск не затирает исходные значения
      # Файл первой версии (15.12.2026) tcp_retries1 не менял: его исходное значение - то, что стоит сейчас.
      [[ "$before" =~ $saved && -z ${BASH_REMATCH[4]} ]] && before+=" tcp_retries1=$(sysctl -n net.ipv4.tcp_retries1)"
    else
      before=$(now)
    fi
    [[ "$before" =~ $saved && -n ${BASH_REMATCH[4]} ]] || { echo "не удалось прочитать прежние значения: $before" >&2; exit 1; }
    cat > "$file.next" <<CONF
# Ставит deploy/setup-pmtu.sh из репозитория сайта. Убрать: deploy/setup-pmtu.sh --off
# Если крупный пакет не дошел до клиента, сервер через 0,6-0,8 секунды переходит на небольшие пакеты:
# без этого сайт не открывается в сетях, где крупные пакеты теряются по пути.
# было: $before
net.ipv4.tcp_mtu_probing = 1
net.ipv4.tcp_base_mss = 512
net.ipv4.tcp_retries1 = 0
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
    [[ "$before" =~ $saved ]] || { echo "в $file нет прежних значений, ничего не меняю" >&2; exit 1; }
    restore=("net.ipv4.tcp_mtu_probing=${BASH_REMATCH[1]}" "net.ipv4.tcp_base_mss=${BASH_REMATCH[2]}")
    [[ -n ${BASH_REMATCH[4]} ]] && restore+=("net.ipv4.tcp_retries1=${BASH_REMATCH[4]}")
    sysctl -q -w "${restore[@]}"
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

#!/usr/bin/env bash
# 在機器人主機上安裝或更新 LINE 訂單詢價機器人(以 root 執行,從 repo 根目錄或任何位置皆可)
#
#   sudo deploy/line_order_bot/install.sh                       # 主機可經 Proxy 連到 PyPI
#   sudo WHEELHOUSE=/media/wheelhouse deploy/line_order_bot/install.sh   # 完全離線:使用事先下載的套件
#
# 再次執行即為更新:程式與套件會被替換,/etc/line-order-bot 的設定與 /var/lib/line-order-bot 的資料不會動。
set -euo pipefail

PREFIX=${PREFIX:-/opt/line-order-bot}
ETC=${ETC:-/etc/line-order-bot}
DATA=${DATA:-/var/lib/line-order-bot}
BOT_USER=${BOT_USER:-lineorderbot}
PYTHON=${PYTHON:-python3}
WHEELHOUSE=${WHEELHOUSE:-}
SKIP_SYSTEMD=${SKIP_SYSTEMD:-}  # 設為 1:不安裝 systemd 服務(例如打包或測試)
HERE=$(cd "$(dirname "$0")" && pwd)
SRC=$(cd "$HERE/../.." && pwd)

[ "$(id -u)" -eq 0 ] || { echo "請以 root 執行" >&2; exit 1; }
"$PYTHON" -c 'import sys; assert sys.version_info >= (3, 10), sys.version' \
  || { echo "需要 Python 3.10 以上" >&2; exit 1; }

id "$BOT_USER" >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin "$BOT_USER"
install -d -o "$BOT_USER" -g "$BOT_USER" -m 750 "$DATA" "$DATA/backups"
install -d -o root -g "$BOT_USER" -m 750 "$ETC"
install -d -m 755 "$PREFIX"

# 程式碼:只需要 line_order_bot 與它用到的 price_compare(品項規格解析)
rm -rf "$PREFIX/app.new"
install -d -m 755 "$PREFIX/app.new"
cp -r "$SRC/line_order_bot" "$SRC/price_compare" "$SRC/requirements-line-bot.txt" "$PREFIX/app.new/"
find "$PREFIX/app.new" -name __pycache__ -prune -exec rm -rf {} +
rm -rf "$PREFIX/app.old"
[ -d "$PREFIX/app" ] && mv "$PREFIX/app" "$PREFIX/app.old"
mv "$PREFIX/app.new" "$PREFIX/app"

[ -x "$PREFIX/venv/bin/python" ] || "$PYTHON" -m venv "$PREFIX/venv"
if [ -n "$WHEELHOUSE" ]; then
  "$PREFIX/venv/bin/pip" install --no-index --find-links "$WHEELHOUSE" -r "$PREFIX/app/requirements-line-bot.txt"
else
  "$PREFIX/venv/bin/pip" install -q -r "$PREFIX/app/requirements-line-bot.txt"
fi

# 設定檔只在第一次安裝時放入,之後不覆蓋
[ -f "$ETC/config.yaml" ] || install -o root -g "$BOT_USER" -m 640 "$HERE/config.yaml.example" "$ETC/config.yaml"
[ -f "$ETC/env" ] || install -o root -g "$BOT_USER" -m 640 "$HERE/env.example" "$ETC/env"

if [ -z "$SKIP_SYSTEMD" ] && [ -d /run/systemd/system ]; then
  install -m 644 "$HERE"/systemd/*.service "$HERE"/systemd/*.timer /etc/systemd/system/
  systemctl daemon-reload
  if systemctl is-active --quiet line-order-bot; then
    systemctl restart line-order-bot
    echo "已更新並重新啟動 line-order-bot"
  fi
else
  echo "(略過 systemd 服務安裝)"
fi

cat <<MSG
安裝完成。接下來:
  1. 編輯 $ETC/env(LINE 金鑰、監聽位址、Proxy)與 $ETC/config.yaml(公司名稱等)
  2. systemctl enable --now line-order-bot line-order-bot-remind.timer line-order-bot-backup.timer
  3. curl http://127.0.0.1:8080/health   # 應回 OK
MSG

#!/usr/bin/env bash
# 蒐集主機每小時排程:更新貴金屬預警頁的價格與技術指標,只推送 /metals/(唯讀抓價,不寄通知)。
# crontab 範例(每小時第 20 分,避開每日排程的時段):
#   20 0-4,7-23 * * * /opt/target-news/repo/deploy/intranet/collector/metals-update.sh >> /var/log/target-news-metals.log 2>&1
set -euo pipefail

ENV_FILE="${ENV_FILE:-/etc/target-news/collector.env}"
set -a; source "$ENV_FILE"; set +a
cd "${REPO_DIR:?REPO_DIR not set}"
BUILD="${BUILD_DIR:-$REPO_DIR/build}/hourly"

rm -rf "$BUILD"
python3 -m metal_alert site --fetch -o "$BUILD/site/metals"   # 抓價失敗就在這裡結束,主機保留上一版
python3 -m target_news_agent intranet --partial --src "$BUILD/site" --out "$BUILD/intranet"
rsync -a --delete "$BUILD/intranet/site/metals/" "${WEB_HOST:?WEB_HOST not set}:${WEB_ROOT:-/srv/target-news/site}/metals/"
echo "== $(date '+%F %T') metals done"

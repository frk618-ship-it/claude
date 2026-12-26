#!/usr/bin/env bash
# 產生完整網站並打包成內網版(不連外部 CDN、無頁面加密,由 SSO 控管存取)。
# 用法(在程式碼目錄執行):build-site.sh <建置資料夾> [intranet 的其他選項,例如 --with-source]
# 輸出:<建置資料夾>/intranet/site。每日排程與 GitHub Actions「打包內網版」共用這個腳本。
set -euo pipefail
BUILD="${1:?build folder}"; shift

rm -rf "$BUILD/site"
python3 -m target_news_agent site -i reports -o "$BUILD/site/news" --root-redirect "$BUILD/site"
if [ -f reports/dashboard/index.html ]; then
  mkdir -p "$BUILD/site/financials"
  cp reports/dashboard/index.html reports/dashboard/dashboard.json reports/dashboard/comparison.csv fin_analyzer/assets/og.png "$BUILD/site/financials/"
  python3 -m fin_analyzer switcher "$BUILD/site/financials/index.html"
fi
# 某一頁產生失敗時不中斷:打包時會從選單拿掉缺少的頁面並顯示警告
python3 -m metal_alert site --fetch -o "$BUILD/site/metals" || python3 -m metal_alert site -o "$BUILD/site/metals" || echo "metals page failed"
python3 -m lead_radar site -o "$BUILD/site/leads" || echo "lead radar page failed"
python3 -m tender_watch site -o "$BUILD/site/tenders" || echo "tender page failed"
python3 -m target_news_agent intranet --src "$BUILD/site" --out "$BUILD/intranet" "$@"

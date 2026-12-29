# CLAUDE.md

靶材產業情報系統:每日新聞、財務儀表板、貴金屬預警、商機雷達,全部以 GitHub Actions 產生資料並發布成 GitHub Pages 網站(有秘密路徑與密碼保護)。使用者以繁體中文(台灣用語)溝通,回覆與網頁文字都用繁中;程式碼註解與 commit 訊息用英文。

## 模組

| 目錄 | 用途 | 主要指令 |
|---|---|---|
| `target_news_agent/` | 靶材產業新聞蒐集、Claude 摘要、網站(`site/news`)、週報、靶材小遊戲(`quiz.html`:題目島 + 鍍膜工坊,後者的程式、模型與 Blender 建模程式在 `assets/sputter/`) | `python -m target_news_agent run / pending / apply-digest / market-fetch / market-apply / site` |
| `fin_analyzer/` | 靶材廠財務指標儀表板(台股 FinMind + MOPS,其他 Yahoo) | `python -m fin_analyzer fetch / mops-trade / dashboard / items` |
| `metal_alert/` | 金銀鉑鈀每小時技術指標預警、一週價格預測、白銀 AI 冠軍模型中心線、email 通知 | `python -m metal_alert run / site --fetch / test-email` |
| `lead_radar/` | 商機雷達(客群熱點、開發名單) | `python -m lead_radar run / site / demo` |
| `tender_watch/` | 政府標案參考(靶材、純鈦、鈦合金、鎳基合金、白銀;g0v 標案 API,關鍵字在 `config/tenders.yaml`);中央造幣廠白銀每公斤單價與對台北 13:00 國際盤價的溢價、招標中案件試算(`prices.py`、`python -m tender_watch silver`,明細在 `reports/tenders/details/`) | `python -m tender_watch fetch / site` |

設定在 `config/*.yaml`(追蹤公司清單是 `config/watchlist.yaml`);資料在 `data/`;每日新聞報告在 `reports/YYYY-MM-DD.json|md`。詳細說明見 `README.md`。

## 開發與測試

```bash
pip install -r requirements-dev.txt      # 雲端環境的 setup script 已自動安裝
set -o pipefail; python -m pytest -q     # 約 230 個測試、30 秒
```

- 串接 pytest 與 commit 時一定要 `set -o pipefail`(曾因 `| tail` 吃掉失敗碼而推出壞掉的測試)。
- 測試中有少數會連 MOPS;沒網路時會失敗但不影響其他測試。
- 改網頁(`*/template.html`、`target_news_agent/site.py`)後,用 Playwright(`/opt/pw-browsers/chromium`)在 1200px 與 390px 寬截圖檢查,確認無橫向捲動、無 JS 錯誤。

## Git 與推送規則

- 每次都推送到 **`main`** 與 **`claude/target-material-news-agent-asmukm`** 兩個分支;不開 PR,除非使用者要求。
- 禁止 force push;遠端有新提交時用 `git fetch origin main && git merge --no-edit origin/main`。
- **`靶材產業新聞`(target-news.yml)執行中不要推 main**:等它的 `news: 靶材產業新聞 YYYY-MM-DD` 提交落地後再推(期間只推功能分支)。
- Commit 結尾加:
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: <本工作階段網址>
  ```
  不要在 commit、程式碼或文件中寫入模型識別字串。
- GitHub 操作只用 `gh api`(REST);`gh pr`、`gh issue` 等 GraphQL 指令無法使用。觸發 workflow:`gh api -X POST repos/frk618-ship-it/claude/actions/workflows/<file>.yml/dispatches -f ref=main [-f 'inputs[x]=y']`。

## 每日新聞摘要流程(排程任務「靶材新聞每日觸發與摘要」,台北 07:27)

觸發蒐集、寫摘要、apply-digest 與提交的完整規則都在 `target-news-digest` 技能(`.claude/skills/target-news-digest/SKILL.md`)。同一個排程任務也會補觸發 `silver-ai-forecast.yml`,週一另外檢查 `tenders.yml` 有沒有跑(沒跑就觸發),並回報招標中的標案與截止日(特別是中央造幣廠白銀)。

## 主要 workflows(`.github/workflows/`)

- `target-news.yml`:蒐集新聞並發布網站;排程時若今天報告已存在,只補抓晚到新聞(`--no-papers`)。Google 新聞連續 5 次回 503/429 就提早停止(結束碼 75、不寫報告),workflow 自動換主機重跑,最多 3 次;被擋的那次顯示失敗是正常的。
- `pages.yml`:main 上 `reports/*.json`、`reports/dashboard/**`、`config/forecasts.yaml`、`config/quiz.yaml` 等變動時重建網站;其他 workflow 也會呼叫它。
- `metal-alert.yml`:每小時預警 + 發布 `/metals/`;`test_email=true` 只寄測試信。
- `silver-ai-forecast.yml`:從私人 repo `silver-ai-data` 還原白銀 AI 冠軍模型並預測(需 `SILVER_DATA_TOKEN`),寫入 `data/metal_alert/silver_ai.json`。
- `silver-ai-train.yml`:手動觸發,用真實行情重新訓練白銀 AI 模型、冠軍裁決並備份回 `silver-ai-data`(`SILVER_DATA_TOKEN` 需可寫入),完成後觸發 `silver-ai-forecast.yml`。輸入 `pred_target=vol` 改訓練波動模型(只決定白銀價格區間寬度,中位數仍用統計模型;模型天數短於頁面時,之後的天數以半衰期 10 個交易日回到過去一年實際波動,見 `metal_alert/forecast.py` 的 `blend_sigma`;須顯著勝過「沿用前 N 日波動」才升冠軍),`vol_residual=true` 讓波動模型改學「相對前 N 日波動的變化」(不看價格水準、輸出限在訓練範圍;目前冠軍是 5 日波動變化模型,因子 ivRvRatio、rvRatio、vixPrices),`layers` 指定每層單元數,`search_trials=N` 先在滾動回測區之前的資料搜尋學習率與層數(`lr`、`depth` 也可直接指定)。
- `fin-report.yml`(財務儀表板,只手動觸發;每月更新由 Claude 排程任務執行)、`fin-mops.yml`(MOPS 應收應付)、`fin-items.yml`(查科目)。
- `weekly-report.yml`:每週一寄週報。
- `tenders.yml`:每週一台北 05:41 自動執行(也可手動),搜尋政府標案 → `reports/tenders/tenders.json` → 發布 `/tenders/`。pcc-api.openfun.app 對訪客依 IP 限流,雲端容器常被擋(429),一律在 Actions 上抓。

## 已知陷阱

- **FinMind** 在雲端容器常回 HTTP 402(限流);大量抓取交給 GitHub Actions。**MOPS** 金額單位是千元,`fin_analyzer/mops.py` 已換算成元;快取在 `data/financials/<代號>/mops_trade.json`。
- **新聞原文與雜訊**:Google News 只有標題,`excerpt.py` 用標題查 Bing 新聞 RSS 取得媒體摘要與原文網址,再依 robots.txt 抓原文開頭(最多 500 字,要和摘要對得上才採用)存進 `snippet`;雲端容器連不到媒體網站,只能在 Actions 上驗證。`processing.py` 的 `is_noise` 刪掉資金流、龍虎榜、行情頁等自動貼文;改規則前先用 `reports/` 已評分的新聞檢查會不會誤刪 3 分以上的。
- **舊聞重新上架**:LINE TODAY、TradingView 等會把數月前的文章換上新日期(實測約佔一成)。`rerun.py` 用標題回查 Google 新聞,30 天前就登過的標 `rerun_of` 並降為 1 分;補查既有報告用 `python -m target_news_agent reruns reports/<日期>.json`。
- **貴金屬報價**:每日報告取主力合約在 COMEX / NYMEX 結算時刻的價格(5 分線,`target_news_agent/metals.py`;時刻在 `config/watchlist.yaml` 的 `settle`)。不要直接用 Yahoo 的 `SI=F`、`PA=F` 日線:最新一根是盤後即時價,歷史則是快到期合約,價位和主力合約不同。週末與美國假日沿用前一交易日;`change_pct` 可能跨兩天比較。換約日的漲跌與預警頁「日漲跌」由 `target_news_agent/futures.py` 找出 `=F` 目前跟的是哪張合約,用同一張的前一日價格比(辨識不出來時預警頁顯示「—」);`reports/market/settlements.json` 逐日記錄結算價與同一張合約的前一日價,週報用它串接算週漲跌,不受換約影響(缺資料的週退回用每日報告);預測、指標與白銀 AI 仍用 `=F` 的長期歷史,要換就得重新回測。預測日期跳過週末與美國休市日(`metal_alert/market_days.py`,silver-ai-trader 有同一份)。
- **白銀 AI 預測**是收盤日後 T+1…T+20(模型直接預測 20 個交易日,用 10 年資料與長期動能因子;白銀頁面預測 20 個交易日,其他金屬 5 個,見 `config/metal_alert.yaml` 的 `forecast_days`);頁面以相對漲跌套到最新價格之後(`metal_alert/silver_ai.py`)。基準日落後超過 2 個交易日、不是冠軍模型、沒有滾動回測紀錄(`model.rolling`,規則改版前的舊冠軍沒有)、有效樣本少於 30 筆,滾動回測的方向命中率沒有顯著贏過「猜多數方向」(p ≥ 0.05),或 AI 第 5 個交易日的漲跌超過 ±21%(`MAX_WEEK_MOVE`),就改用統計模型;單一保留集的命中率只顯示、不當門檻。
- **Email**:寄件人必須和 SMTP 帳號同網域,否則會被 DMARC 判定冒名進垃圾信;`ALERT_EMAIL_FROM` 要填完整地址(secret 不能引用另一個 secret)。`python -m metal_alert test-email` 會印出網域一致性檢查。
- **AI 波動區間校準**:AI 波動直接畫的 80% 區間偏窄(實際涵蓋 5 日 67%、20 日 72%),所以依它過去約 250 筆預測的實際誤差放寬(`forecast.py` 的 `vol_scales`),回測涵蓋 5 日 83%、20 日 80%。過去預測在 `data/metal_alert/silver_ai_vol_history.json`,`silver-ai-forecast.yml` 每次預測後自動追加。**換冠軍後要用新模型的滾動回測重建這個檔並更新 `silver_ai.py` 的 `BAND_BACKTEST`**;在那之前頁面顯示未校準、尚未回測。
- **Android 桌面小工具**讀 `reports/widget/latest.json`(`target_news_agent/widget_feed.py`,每次 `write_reports` 自動更新,只取最新一份已評分的報告)。網址與欄位(date、news 的 id/head/side/source/url、metals、trends)不要改名或刪除,否則手機上的小工具會失效;短標題取自 `reason` 冒號後的文字,所以 `reason` 要能單獨看懂。
- **發布網站**:`pages.yml`、`target-news.yml`、`metal-alert.yml` 都會整站覆蓋;新增頁面時三個都要加建置步驟(有測試檢查),否則頁面會被蓋掉。
- **內網版**:`deploy/intranet/collector/build-site.sh` 是每日排程與「打包內網版」共用的建站腳本,新增頁面時也要加在這裡;沒產生的頁面會自動從選單移除。
- **首頁「原料、產能與廠商動向」**:資料在 `reports/market/market.json`,程式在 `target_news_agent/market.py`,只出現在首頁。LME 銅、鋁由 `target-news.yml` 的 `market-fetch` 抓 Westmetall;其他金屬報價、擴產、廠商動向與晶圓廠投資由每日摘要任務查原文後用 `market-apply` 併入(規則在 `target-news-digest` 技能)。每個數字都要有日期與來源連結,不放營收、毛利、股價;資料檔壞掉時首頁只會少這個區塊,不會中斷建站。
- **首頁新功能提示**:上線讀者看得到的新功能時,在 `config/updates.yaml` 加一筆(新的 `id`),新聞首頁會顯示提示條 30 天。
- 網站有 `SITE_PATH` / `SITE_PASSWORD` 保護;repo 是公開的,不要提交任何金鑰或個資。

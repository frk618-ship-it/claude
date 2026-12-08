# LINE 訂單詢價機器人 — 地端部署

機器人程式、資料庫與所有詢價、報價資料都在**公司自己的主機**上。唯一無法放在地端的是 LINE 平台本身:客戶與窗口的訊息經由 LINE 的伺服器傳遞,所以:

- **連入**:LINE 平台要能從網際網路以 HTTPS 呼叫 webhook → 需要一台對外的反向代理(DMZ)。
- **連出**:機器人要能連到 `api.line.me:443` 回覆與推播訊息 → 可經公司 Proxy。

除此之外沒有任何對外連線。客戶訊息預設在地端以規則解析,**不會送到外部 AI 服務**(`use_claude: false`);只有在設定檔明確開啟、並放行 `api.anthropic.com` 時才會使用 Claude。

## 架構

```
                網際網路                │        DMZ          │            內部網路
                                       │                     │
 客戶 / 窗口 ── LINE 平台 ──HTTPS 443──►│ Nginx 反向代理       │──HTTP 8080──► 機器人主機
                    ▲                  │ 只轉送 POST /callback│              line-order-bot(systemd)
                    │                  │                     │              SQLite:/var/lib/line-order-bot
                    └──────── HTTPS 443(api.line.me,經公司 Proxy)◄──────────┘
```

規模小時可以單機部署:Nginx 與機器人在同一台 DMZ 主機,機器人只聽 `127.0.0.1:8080`。

## 防火牆 / 網路需求

| 方向 | 來源 → 目的 | 埠 | 說明 |
|---|---|---|---|
| 連入 | 網際網路 → DMZ 反向代理 | 443(80 只用於憑證驗證與轉址) | LINE 不提供固定的來源 IP,所以不能用 IP 白名單;由機器人驗證 `X-Line-Signature` 簽章擋掉偽造請求 |
| 內部 | DMZ 反向代理 → 機器人主機 | 8080 | 只允許反向代理這一台 |
| 連出 | 機器人主機 → `api.line.me` | 443 | 可經公司 HTTPS Proxy(在 `env` 設 `HTTPS_PROXY`) |
| 連出(選用) | 機器人主機 → `api.anthropic.com` | 443 | 只有 `use_claude: true` 時需要 |

反向代理的憑證必須由**公開受信任的 CA** 簽發(Let's Encrypt、TWCA 等),LINE 不接受自簽或公司內部 CA 憑證。

## 主機需求

- Linux(RHEL / Rocky / Ubuntu / Debian 皆可)、systemd、Python 3.10 以上(建議 3.12)。
- 資源很小:1 vCPU、512 MB RAM、1 GB 磁碟就足夠一般用量。
- 套件只有 PyYAML 與 pydantic(`requirements-line-bot.txt`);開啟 Claude 時另需 `anthropic`。

## 內容

```
install.sh                    安裝 / 更新腳本(在機器人主機以 root 執行)
env.example                   /etc/line-order-bot/env 範本:LINE 金鑰、監聽位址、Proxy
config.yaml.example           /etc/line-order-bot/config.yaml 範本:公司名稱、幣別、報價有效天數等
nginx/line-order-bot.conf     DMZ 反向代理設定範例
systemd/line-order-bot.service             webhook 服務(權限最小化、只能寫資料目錄)
systemd/line-order-bot-remind.{service,timer}  上班時間每小時提醒逾時未報價
systemd/line-order-bot-backup.{service,timer}  每天 02:30 線上備份資料庫,保留 30 份
```

安裝後的位置:

| 路徑 | 內容 |
|---|---|
| `/opt/line-order-bot/app` | 程式碼(`line_order_bot`、`price_compare`) |
| `/opt/line-order-bot/venv` | Python 虛擬環境 |
| `/etc/line-order-bot/` | `env`(金鑰,640 root:lineorderbot)、`config.yaml` |
| `/var/lib/line-order-bot/` | `orders.sqlite3` 與 `backups/`(只有服務帳號 `lineorderbot` 可寫) |

## 部署步驟

### 1. LINE 官方帳號(業務 / 行銷負責人)

1. 在 [LINE Developers](https://developers.line.biz/) 用公司的 LINE 官方帳號建立 **Messaging API channel**。
2. 記下 **Channel secret**(Basic settings)與 **Channel access token (long-lived)**(Messaging API 頁籤)。
3. Messaging API 頁籤開啟「Allow bot to join group chats」。
4. 在 LINE Official Account Manager 關閉「自動回應訊息」,避免與機器人重複回覆。

### 2. 機器人主機(資訊部門)

```bash
# 取得程式碼(公司內部 Git 或拷貝 repo),在 repo 根目錄執行
sudo deploy/line_order_bot/install.sh

sudo vi /etc/line-order-bot/env           # 填 LINE_CHANNEL_SECRET、LINE_CHANNEL_ACCESS_TOKEN、BOT_HOST、HTTPS_PROXY
sudo vi /etc/line-order-bot/config.yaml   # 公司名稱、預設幣別、報價有效天數、提醒時間

sudo systemctl enable --now line-order-bot line-order-bot-remind.timer line-order-bot-backup.timer
curl http://127.0.0.1:8080/health          # 應回 OK
journalctl -u line-order-bot -f            # 查看紀錄
```

兩台部署時,把 `env` 的 `BOT_HOST` 設成機器人主機的內部 IP,並用主機防火牆只允許反向代理連入 8080,例如:

```bash
sudo firewall-cmd --permanent --add-rich-rule='rule family=ipv4 source address=10.0.10.5/32 port port=8080 protocol=tcp accept'
sudo firewall-cmd --reload
```

#### 完全離線的主機(不能連 PyPI)

在一台可上網、作業系統與 Python 版本相同的電腦下載套件,再拷貝到機器人主機:

```bash
pip download -r requirements-line-bot.txt -d wheelhouse
# 帶到機器人主機後
sudo WHEELHOUSE=/path/to/wheelhouse deploy/line_order_bot/install.sh
```

### 3. DMZ 反向代理(資訊部門)

1. 申請對外網域(例如 `line-bot.公司網域`)與公開 CA 憑證。
2. 參考 `nginx/line-order-bot.conf`,換上網域、憑證路徑與機器人主機的內部 IP,放到 `/etc/nginx/conf.d/`,`nginx -t && systemctl reload nginx`。
3. 從外部確認:`curl -i https://line-bot.公司網域/callback` 應回 403(只接受 POST),其他路徑回 404。

### 4. 接上 LINE

1. LINE Developers → Messaging API → Webhook URL 填 `https://line-bot.公司網域/callback`,按 **Verify** 應顯示成功,並開啟「Use webhook」。
2. 把官方帳號加入**內部窗口群組**,在群組輸入 `/id`,把回覆的 `groupId` 填入 `/etc/line-order-bot/env` 的 `LINE_STAFF_GROUP_ID`,`sudo systemctl restart line-order-bot`。
3. 用個人 LINE 加官方帳號好友,傳「鈦靶 4N5 Φ300x6.35mm 50公斤」測試;窗口群組應收到新詢價通知,在群組輸入 `/說明` 查看指令。

## 維運

| 項目 | 做法 |
|---|---|
| 查看紀錄 | `journalctl -u line-order-bot`;反向代理的存取紀錄在 `/var/log/nginx/line-order-bot.access.log` |
| 健康檢查 | 監控系統定期 `GET http://<機器人主機>:8080/health`,應回 200 OK |
| 查詢詢價 | `sudo -u lineorderbot /opt/line-order-bot/venv/bin/python -m line_order_bot -c /etc/line-order-bot/config.yaml list --all`(在 `/opt/line-order-bot/app` 目錄執行) |
| 備份 | 每天 02:30 自動產生 `/var/lib/line-order-bot/backups/orders-日期.sqlite3`(服務執行中也能取得一致的備份),保留 30 份;請再由公司備份系統複製到 NAS / 異地 |
| 還原 | `systemctl stop line-order-bot`,把備份檔複製成 `/var/lib/line-order-bot/orders.sqlite3`(擁有者 lineorderbot),再 `systemctl start line-order-bot` |
| 更新程式 | 取得新版程式碼後再執行一次 `install.sh`:會替換程式與套件並重新啟動服務,設定與資料不變;前一版保留在 `/opt/line-order-bot/app.old` |
| 更換金鑰 | LINE Developers 重新發行 access token → 更新 `/etc/line-order-bot/env` → `systemctl restart line-order-bot` |

## 資安注意事項

- 機器人只接受簽章正確的 webhook(用 Channel secret 驗證 HMAC-SHA256),其他請求一律回 401;反向代理只開放 `POST /callback` 並限制請求速率與大小。
- 服務以無登入權限的 `lineorderbot` 帳號執行,systemd 限制它只能寫 `/var/lib/line-order-bot`。
- `/etc/line-order-bot/env` 存放金鑰,權限 640(root 可寫、服務帳號可讀),不要放進版本控制。
- 資料庫內有客戶的 LINE user ID、顯示名稱與詢價、報價內容,屬於客戶個人資料與營業資料,請比照公司個資規範控管主機登入與備份檔存取。
- 訊息內容在 LINE 平台傳遞時由 LINE 處理,這部分無法地端化;報價等敏感資訊只會出現在客戶與官方帳號的 1 對 1 對話及內部窗口群組。

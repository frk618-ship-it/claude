# Lumi 視訊交友

極簡風格的視訊交友網站,含會員註冊與管理後台。品牌、文案、主播皆為原創 / 虛構,版面依同類網站的常見結構自行設計。

後端只用 Python(3.10+)標準函式庫與 SQLite,不必安裝套件。

## 啟動

在 repo 根目錄執行:

```bash
python -m video_chat create-admin you@example.com   # 建立管理員(會詢問密碼,沒有預設密碼)
python -m video_chat serve                          # 前台 http://127.0.0.1:8000 後台 /admin.html
```

資料庫預設在 `data/video_chat/lumi.sqlite3`(已加入 .gitignore),可用 `--db` 或 `LUMI_DB` 變更。

對外開放時請放在 HTTPS 反向代理(Caddy、nginx)後面,並加上 `serve --https --trust-proxy`。代理必須自行設定 `X-Forwarded-For`。

直接打開 `index.html`(或靜態預覽)會進入**示範模式**:由 `demo-api.js` 在瀏覽器裡模擬後端,不收集密碼,沒有安全性。

## 功能

- **會員**:Email 註冊(驗證滿 18 歲)、登入 / 登出、個人資料、修改密碼、收藏、簽到、點數紀錄、儲值申請
- **後台**:總覽、會員(搜尋、停權、設管理員、調整點數、重設密碼)、儲值審核、主播新增 / 編輯 / 上下架、操作紀錄

## 安全設計

- 密碼以 scrypt 加鹽雜湊;登入 cookie 為 HttpOnly + SameSite=Strict,資料庫只存 token 雜湊
- 每個 `admin/` API 都在伺服器檢查權限;停權、變更角色、重設密碼會立即登出該帳號
- 登入失敗與註冊次數有限制(存在記憶體,重啟會歸零)
- 點數、計費、訂單入帳都由伺服器在交易中處理,同一筆訂單只會入帳一次

## 尚未包含

真正的雙方視訊(對方畫面與回話為模擬)、金流串接、Email 驗證與自助找回密碼、嚴格的年齡驗證(目前只憑自填生日)。

## 測試

`python -m pytest tests/test_video_chat.py`

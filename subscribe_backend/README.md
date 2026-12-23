# 每日摘要訂閱:後端設定(只需做一次,約 10 分鐘)

網站是靜態頁、這個 repo 又是公開的,所以訂閱者的 Email 存在您自己的私人 Google 試算表,不會進 repo。

1. 用要管理名單的 Google 帳號開一份新的試算表(不要分享給別人),選「擴充功能 → Apps Script」。
2. 把 `Code.gs` 的內容整份貼上,取代原本的程式,儲存。
3. 上方函式選 `setup`,按「執行」並同意授權;在「執行紀錄」複製 `SUBSCRIBE_KEY = ` 後面的字串。
4. 右上「部署 → 新增部署作業」,類型選「網頁應用程式」,執行身分選「我」,誰可以存取選「所有人」,部署後複製網址(結尾是 `/exec`)。
5. 到 GitHub repo 的 Settings → Secrets and variables → Actions 新增兩個 secret:
   - `SUBSCRIBE_URL`:步驟 4 的網址
   - `SUBSCRIBE_KEY`:步驟 3 的字串(不要貼到聊天或 repo)
6. 到 Actions 手動執行一次「發布網站」,首頁就會出現「訂閱每日摘要」按鈕。

之後改 `Code.gs` 時,用「部署 → 管理部署作業 → 編輯 → 新版本」更新,網址才不會變。

- 訂閱要經信箱確認才生效;每封信都有取消連結,取消後 Email 會直接從名單刪除。
- 每天的 Claude 摘要推送到 main 後,`daily-email.yml` 會寄出當天摘要;同一人同一天只寄一次。寄信使用原有的 SMTP secrets。

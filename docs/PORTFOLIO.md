# AeroBrief：作品集用文案

這份文件是給接案平台（Tasker 出任務、518、Upwork、個人網站等）直接複製使用的介紹文字。
技術細節請看 [README](../README.md)。

- Demo：https://aerobrief.vercel.app/?icao=RCTP
- 原始碼：https://github.com/pear0806/aerobrief
- 截圖：`docs/screenshots/desktop.png`、`docs/screenshots/mobile.png`

---

## 短版（約 100 字，適合作品卡片）

**AeroBrief｜飛行前簡報儀表板（個人專案，前後端獨立開發）**

輸入機場代碼，一頁整合天氣、預報、航行公告與即時航班雷達，並自動推薦可用跑道。後端同時串接 4 個外部資料來源，任一來源故障時網站仍可正常使用。具備 340+ 自動化測試與 CI，支援手機並可安裝成 App。

技術：React、Python FastAPI、Leaflet 地圖、Docker、GitHub Actions、Vercel / Render

---

## 長版（案例說明，適合作品詳細頁）

### 專案背景

模擬飛行玩家在起飛前，需要分別到 4 個網站查詢機場天氣、天氣預報、航行公告（NOTAM）與線上航管狀態，再自行計算每條跑道的頂風與側風，判斷該用哪條跑道。資料分散、格式難讀，而且容易漏看跑道關閉之類的重要公告。

### 我做了什麼

- **需求整理與產品設計**：把「查資料」變成「給結論」，畫面最上方直接顯示建議跑道、天氣等級與是否有跑道關閉。
- **後端（Python / FastAPI）**：一次請求並行向多個外部服務取資料並整合；設計快取與故障備援，外部服務當機時回傳最近一次的資料並清楚標示。
- **資料解析**：把純文字的航行公告自動分類，判斷哪些跑道或整座機場被關閉，並從推薦中排除。
- **前端（React）**：桌面與手機版面、互動地圖、即時航班雷達每 15 秒更新，可安裝成手機 App（PWA）。
- **測試與上線**：前後端共 340+ 個自動化測試、真實瀏覽器端對端測試（含無障礙檢查），每次提交由 GitHub Actions 自動驗證；以 Docker 容器化，前端部署於 Vercel、後端部署於 Render。

### 技術挑戰與解法

| 挑戰 | 解法 |
| ---- | ---- |
| 外部資料來源不穩定，偶爾變慢或當機 | 快取加上「過期仍可備援」機制；同一筆資料的並行請求合併成一次，降低對外部服務的負擔 |
| 航行公告是自由格式的純文字，難以程式判讀 | 撰寫解析規則並用真實公告資料建立測試，判斷採保守原則，寧可多提醒也不漏報 |
| 免費主機閒置會休眠，第一次開啟很慢 | 排程定期喚醒、前端開頁即預熱後端、載入中顯示明確提示並自動重試 |
| 對外公開的網站要防濫用 | 每個 IP 的流量限制、嚴格的瀏覽器安全標頭（CSP / HSTS）、維運端點需要金鑰 |

### 成果

- 一頁取代原本 4 個網站的查詢流程，直接得到建議跑道。
- 後端測試覆蓋率 97%，每次修改都有自動化測試把關。
- 任一外部資料來源故障時網站仍可使用，並清楚告知使用者資料狀態。

### 這個專案能說明我可以幫你做什麼

- 從零開始建立前後端完整的網站或內部工具，並部署上線
- 串接第三方 API，處理不穩定、格式雜亂的外部資料
- 儀表板、地圖與即時資料呈現
- 有自動化測試與 CI 的可維護程式碼，交付後方便後續修改

---

## English version

**AeroBrief: flight briefing dashboard (solo full-stack project)**

Enter an airport code and get weather, forecasts, NOTAMs and a live traffic radar on one page, with a recommended runway. The FastAPI backend aggregates four external data sources in parallel and keeps working when any of them fails, using stale-if-error caching and request coalescing. The React PWA works on desktop and mobile. 340+ automated tests (97% backend coverage), Playwright end-to-end tests with accessibility checks, GitHub Actions CI, Docker, deployed on Vercel and Render.

Live demo: https://aerobrief.vercel.app/?icao=RCTP

// 產生 README 用的截圖（npm run screenshots）。
// 與 e2e 共用假資料與 API 攔截，不需要後端或金鑰（底圖圖磚會真的下載，需要網路）；輸出到 repo 根目錄的 docs/screenshots/。
import { fileURLToPath } from "node:url";

import { test } from "@playwright/test";

import { mockNetwork } from "../fixtures.js";

const OUT = new URL("../../../docs/screenshots/", import.meta.url);
const out = (name) => fileURLToPath(new URL(name, OUT));

const open = async (page) => {
	await mockNetwork(page, { realTiles: true });
	await page.goto("/?icao=RCTP");
	await page.waitForSelector(".dashboard-layout");
	await page.waitForSelector(".leaflet-container");
	await page.waitForLoadState("networkidle");
	await page.waitForTimeout(1500); // 等進場動畫、雷達取景與圖磚淡入
};

test("desktop", async ({ page }, info) => {
	test.skip(info.project.name !== "desktop");
	await open(page);
	await page.screenshot({ path: out("desktop.png") });
	await page.screenshot({ path: out("desktop-full.png"), fullPage: true });
});

test("mobile", async ({ page }, info) => {
	test.skip(info.project.name !== "mobile");
	await open(page);
	await page.screenshot({ path: out("mobile.png") });
});

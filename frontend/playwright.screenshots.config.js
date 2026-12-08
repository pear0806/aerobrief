import { defineConfig } from "@playwright/test";

import base from "./playwright.config.js";

// 只跑截圖腳本；其餘（瀏覽器、viewport、vite preview）沿用 e2e 設定
export default defineConfig({
	...base,
	testDir: "e2e/screenshots",
	testIgnore: [],
	retries: 0,
	reporter: "list",
});

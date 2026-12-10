// 路由攔截（不連任何外部服務）；範例資料本身在 src/demo/demoBriefing.js，與 Demo 模式共用。

import { makeBriefing } from "../src/demo/demoBriefing.js";

export { makeBriefing };

const PNG_1PX = Buffer.from(
	"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
	"base64",
);

/** 攔截 API 與地圖圖磚；回傳實際收到的 gateway 請求與所有第三方主機，供斷言使用。 */
export const mockNetwork = async (page, { briefing = makeBriefing, failWith = null, realTiles = false } = {}) => {
	const gatewayCalls = [];
	const externalHosts = new Set();
	await page.route("**/*", async (route) => {
		const url = new URL(route.request().url());
		if (url.host.startsWith("localhost")) return route.continue();
		externalHosts.add(url.host);
		if (url.pathname === "/api/status") {
			// main.jsx 開頁時的後端預熱請求
			return route.fulfill({ status: 200, contentType: "application/json",
				headers: { "access-control-allow-origin": "*" },
				body: JSON.stringify({ status: "online" }) });
		}
		if (url.pathname === "/api/gateway") {
			const body = JSON.parse(route.request().postData() || "{}");
			gatewayCalls.push(body);
			if (failWith) {
				return route.fulfill({ status: failWith.status, contentType: "application/json",
					body: JSON.stringify({ success: false, data: null, error: { message: failWith.message } }) });
			}
			return route.fulfill({ status: 200, contentType: "application/json",
				headers: { "access-control-allow-origin": "*" },
				body: JSON.stringify({ success: true, data: briefing(body.payload?.icao || "RCTP"), error: null }) });
		}
		if (route.request().resourceType() === "image") {
			if (realTiles) return route.continue(); // 只有截圖腳本會開：載入真實底圖
			return route.fulfill({ status: 200, contentType: "image/png", body: PNG_1PX });
		}
		return route.abort();
	});
	return { gatewayCalls, externalHosts };
};

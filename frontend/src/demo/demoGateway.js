// Demo 模式的 gateway：回傳與後端 /api/gateway 相同格式的資料，但完全在瀏覽器內產生。
// 只在 Demo 模式下以動態 import 載入，不會進到一般使用者的主程式包。

import { makeBriefing } from "./demoBriefing.js";
import { DEMO_ICAO } from "./demoMode.js";

/** 模擬一點網路延遲，讓載入骨架有機會出現，操作感比較接近真實。 */
export const DEMO_LATENCY_MS = 350;
/** 航機沿航向移動，每 10 分鐘回到起點，避免開著不關的頁面上航機越飛越遠。 */
export const TRAFFIC_LOOP_MS = 10 * 60_000;

const NM_PER_DEG_LAT = 60;
const startedAt = Date.now();

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** 依地速與航向，把航機往前推 elapsedMs 毫秒（平面近似，距離短時夠用）。 */
export function moveTraffic(vatsim, elapsedMs) {
	const hours = elapsedMs / 3_600_000;
	const move = (p) => {
		const nm = p.groundspeed * hours;
		const rad = (p.heading * Math.PI) / 180;
		const dLat = (nm * Math.cos(rad)) / NM_PER_DEG_LAT;
		const dLon =
			(nm * Math.sin(rad)) /
			(NM_PER_DEG_LAT * Math.cos((p.latitude * Math.PI) / 180));
		return { ...p, latitude: p.latitude + dLat, longitude: p.longitude + dLon };
	};
	return {
		...vatsim,
		arrivals: vatsim.arrivals.map(move),
		departures: vatsim.departures.map(move),
		cruisings: vatsim.cruisings.map(move),
	};
}

/**
 * 對應後端的 action。錯誤一律丟出一般 Error（不是 TypeError），
 * useGateway 會把它當成明確答案直接顯示，不會重試。
 */
export async function demoRequest(action, payload, now = Date.now()) {
	await sleep(DEMO_LATENCY_MS);
	const icao = String(payload?.icao || "").trim().toUpperCase();
	if (icao !== DEMO_ICAO) {
		throw new Error(
			`Demo 模式只有 ${DEMO_ICAO}（臺灣桃園國際機場）的範例資料。要查詢其他機場，請切換到即時資料版。`,
		);
	}
	const briefing = makeBriefing(icao);
	const vatsim = moveTraffic(briefing.vatsim, (now - startedAt) % TRAFFIC_LOOP_MS);

	if (action === "GET_FULL_BRIEFING") return { ...briefing, vatsim };
	if (action === "GET_VATSIM") return vatsim;
	throw new Error(`Demo 模式不支援的操作：${action}`);
}

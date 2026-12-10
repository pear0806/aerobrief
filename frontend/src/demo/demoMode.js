// Demo 模式：網址帶 ?demo 時，前端改用內建範例資料，完全不連後端。
// 給作品集與第一次來的訪客用：秒開、不受免費主機休眠影響，也不消耗 AVWX 額度。

export const DEMO_ICAO = "RCTP";

const currentHref = () => {
	try {
		return window.location.href;
	} catch {
		return "";
	}
};

/** 網址是否帶有 ?demo（值不限，例如 ?demo、?demo=1）。 */
export function isDemoMode(href = currentHref()) {
	try {
		return new URL(href).searchParams.has("demo");
	} catch {
		return false;
	}
}

/**
 * 同一頁的即時資料版網址：拿掉 demo 參數，其餘保留；
 * 有傳 icao 時帶上 ?icao=，切過去會直接查同一座機場。
 */
export function liveUrl(icao, href = currentHref()) {
	const url = new URL(href);
	url.searchParams.delete("demo");
	if (icao) url.searchParams.set("icao", icao);
	return url.toString();
}

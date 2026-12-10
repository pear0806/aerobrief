import { liveUrl } from "../demo/demoMode.js";

/** Demo 模式提示：告訴訪客目前看的是範例資料，並提供切換到即時資料版的連結。 */
export default function DemoBanner({ icao }) {
	return (
		<aside className="demo-banner" aria-label="Demo 模式說明">
			<span className="demo-badge">DEMO</span>
			<p>
				目前顯示 RCTP 的範例資料，雷達上的航機為模擬移動，不會連線到即時服務。
			</p>
			<a href={liveUrl(icao)}>查看即時資料版 →</a>
		</aside>
	);
}

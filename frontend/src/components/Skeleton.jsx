import "../assets/styles/Skeleton.css";

const Skeleton = ({ slow = false }) => {
	return (
		<div className="radar-loader-container" role="status" aria-live="polite">
			<div className="radar-scope" aria-hidden="true">
				<div className="radar-sweep"></div>
				<div className="radar-grid"></div>
			</div>
			<p className="loading-text">
				📡 塔台連線中... 正在獲取最新氣象與流量
			</p>
			{slow && (
				<p className="loading-text slow-hint">
					伺服器正在喚醒中（免費主機閒置後會休眠，首次查詢最多約 1 分鐘），請稍候…
				</p>
			)}
		</div>
	);
};

export default Skeleton;

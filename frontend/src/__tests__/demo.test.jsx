import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App.jsx";
import DemoBanner from "../components/DemoBanner.jsx";
import { makeBriefing } from "../demo/demoBriefing.js";
import { DEMO_LATENCY_MS, demoRequest, moveTraffic, TRAFFIC_LOOP_MS } from "../demo/demoGateway.js";
import { DEMO_ICAO, isDemoMode, liveUrl } from "../demo/demoMode.js";
import { useGateway, warmUpBackend } from "../hooks/useGateway.js";

// Leaflet 在 jsdom 不可用，且與這裡要驗證的邏輯無關
vi.mock("../components/Radar", () => ({ default: () => <div data-testid="radar" /> }));

const setUrl = (path) => window.history.replaceState(null, "", path);

beforeEach(() => {
	localStorage.clear();
	setUrl("/");
});
afterEach(() => {
	vi.useRealTimers();
	vi.restoreAllMocks();
	setUrl("/");
});

describe("demoMode", () => {
	it("detects ?demo with or without a value", () => {
		expect(isDemoMode("https://a.test/?demo")).toBe(true);
		expect(isDemoMode("https://a.test/?icao=RCTP&demo=1")).toBe(true);
		expect(isDemoMode("https://a.test/?icao=RCTP")).toBe(false);
		expect(isDemoMode("not a url")).toBe(false);
	});

	it("reads the current page URL by default", () => {
		setUrl("/?demo");
		expect(isDemoMode()).toBe(true);
		setUrl("/");
		expect(isDemoMode()).toBe(false);
	});

	it("liveUrl drops only the demo parameter and can pin the airport", () => {
		expect(liveUrl(undefined, "https://a.test/?icao=RCTP&demo=1")).toBe("https://a.test/?icao=RCTP");
		expect(liveUrl(undefined, "https://a.test/?demo")).toBe("https://a.test/");
		expect(liveUrl("RCTP", "https://a.test/?demo")).toBe("https://a.test/?icao=RCTP");
	});
});

describe("demoGateway", () => {
	it("moveTraffic flies each aircraft along its heading", () => {
		const vatsim = {
			arrivals: [{ latitude: 0, longitude: 0, heading: 90, groundspeed: 60 }],
			departures: [{ latitude: 0, longitude: 0, heading: 0, groundspeed: 60 }],
			cruisings: [],
		};
		const moved = moveTraffic(vatsim, 3_600_000); // 1 小時、60 kt → 60 NM = 1 度
		expect(moved.arrivals[0].longitude).toBeCloseTo(1, 5);
		expect(moved.arrivals[0].latitude).toBeCloseTo(0, 5);
		expect(moved.departures[0].latitude).toBeCloseTo(1, 5);
		expect(moveTraffic(vatsim, 0).arrivals[0]).toEqual(vatsim.arrivals[0]);
	});

	it("returns a full briefing and VATSIM data shaped like the real API", async () => {
		vi.useFakeTimers();
		const full = demoRequest("GET_FULL_BRIEFING", { icao: "rctp" });
		await vi.advanceTimersByTimeAsync(DEMO_LATENCY_MS);
		const briefing = await full;
		expect(briefing.icao).toBe(DEMO_ICAO);
		expect(briefing.runways.length).toBeGreaterThan(0);
		expect(briefing.closures.closed_runways).toEqual(["05R", "23L"]);

		const radar = demoRequest("GET_VATSIM", { icao: "RCTP" });
		await vi.advanceTimersByTimeAsync(DEMO_LATENCY_MS);
		const vatsim = await radar;
		expect(vatsim.arrivals).toHaveLength(makeBriefing().vatsim.arrivals.length);
		expect(vatsim.controllers[0].callsign).toBe("RCTP_TWR");
	});

	it("traffic positions loop instead of drifting forever", async () => {
		vi.useFakeTimers();
		const a = demoRequest("GET_VATSIM", { icao: "RCTP" }, Date.now());
		const b = demoRequest("GET_VATSIM", { icao: "RCTP" }, Date.now() + TRAFFIC_LOOP_MS);
		await vi.advanceTimersByTimeAsync(DEMO_LATENCY_MS);
		expect((await b).arrivals[0].latitude).toBeCloseTo((await a).arrivals[0].latitude, 6);
	});

	it("rejects other airports and unknown actions with a readable message", async () => {
		vi.useFakeTimers();
		const other = demoRequest("GET_FULL_BRIEFING", { icao: "KJFK" }).catch((e) => e);
		const unknown = demoRequest("DELETE_EVERYTHING", { icao: "RCTP" }).catch((e) => e);
		const missing = demoRequest("GET_FULL_BRIEFING").catch((e) => e);
		await vi.advanceTimersByTimeAsync(DEMO_LATENCY_MS);
		expect((await other).message).toMatch(/只有 RCTP/);
		expect((await unknown).message).toMatch(/不支援/);
		expect((await missing).message).toMatch(/只有 RCTP/);
	});
});

describe("useGateway in demo mode", () => {
	it("never touches the network, including the warm-up ping", async () => {
		setUrl("/?demo");
		const spy = vi.spyOn(globalThis, "fetch");
		expect(await warmUpBackend()).toBeNull();

		const h = renderHook(() => useGateway());
		let p;
		act(() => {
			p = h.result.current.callGateway("GET_FULL_BRIEFING", { icao: "RCTP" });
		});
		let data;
		await act(async () => {
			data = await p;
		});
		expect(data.icao).toBe("RCTP");
		expect(spy).not.toHaveBeenCalled();
		expect(h.result.current.error).toBeNull();
	});

	it("shows the demo error for other airports without retrying", async () => {
		setUrl("/?demo");
		const spy = vi.spyOn(globalThis, "fetch");
		const h = renderHook(() => useGateway());
		let p;
		act(() => {
			p = h.result.current.callGateway("GET_FULL_BRIEFING", { icao: "EGLL" });
		});
		await act(async () => {
			expect(await p).toBeNull();
		});
		expect(h.result.current.error).toMatch(/只有 RCTP/);
		expect(spy).not.toHaveBeenCalled();
	});
});

describe("Demo UI", () => {
	it("DemoBanner links to the live version of the same airport", () => {
		setUrl("/?demo");
		render(<DemoBanner icao="RCTP" />);
		const link = screen.getByRole("link", { name: /即時資料版/ });
		expect(link.getAttribute("href")).toBe(`${window.location.origin}/?icao=RCTP`);
	});

	it("App in demo mode auto-loads RCTP, shows the banner and keeps ?demo in the URL", async () => {
		setUrl("/?demo");
		const spy = vi.spyOn(globalThis, "fetch");
		render(<App />);
		expect(screen.getByLabelText("Demo 模式說明")).toBeTruthy();
		expect(await screen.findByRole("region", { name: /RCTP 簡報摘要/ }, { timeout: 3000 })).toBeTruthy();
		expect(screen.getByRole("link", { name: /即時資料版/ }).getAttribute("href")).toMatch(/\?icao=RCTP$/);

		fireEvent.change(screen.getByPlaceholderText(/機場代碼/), { target: { value: "RCSS" } });
		fireEvent.click(screen.getByText(/查詢氣象/));
		expect(await screen.findByText(/只有 RCTP/, {}, { timeout: 3000 })).toBeTruthy();
		expect(spy).not.toHaveBeenCalled();
		expect(isDemoMode()).toBe(true);
	});

	it("without ?demo there is no banner", () => {
		vi.spyOn(globalThis, "fetch").mockResolvedValue({ ok: true, status: 200, json: async () => ({}) });
		render(<App />);
		expect(screen.queryByLabelText("Demo 模式說明")).toBeNull();
	});
});

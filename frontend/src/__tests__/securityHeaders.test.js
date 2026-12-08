import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

// vitest 在 frontend/ 底下執行（本機與 CI 都是）。安全標頭只維護 vercel.json 這一份。
const vercel = JSON.parse(readFileSync(resolve(process.cwd(), "vercel.json"), "utf8"));
const all = vercel.headers.find((h) => h.source === "/(.*)").headers;
const headers = Object.fromEntries(all.map((h) => [h.key, h.value]));
const CSP = headers["Content-Security-Policy"];
const directives = Object.fromEntries(
	CSP.split("; ").map((x) => [x.split(" ")[0], x.split(" ").slice(1)]),
);

describe("security headers (vercel.json)", () => {
	it("sets the baseline hardening headers", () => {
		expect(headers["X-Content-Type-Options"]).toBe("nosniff");
		expect(headers["X-Frame-Options"]).toBe("DENY");
		expect(headers["Referrer-Policy"]).toBe("strict-origin-when-cross-origin");
		expect(headers["Strict-Transport-Security"]).toMatch(/max-age=\d{7,}/);
		expect(headers["Permissions-Policy"]).toMatch(/geolocation=\(\)/);
	});

	it("hashed assets are cached immutably", () => {
		const a = vercel.headers.find((h) => h.source === "/assets/(.*)").headers[0];
		expect(a.value).toMatch(/max-age=31536000.*immutable/);
	});

	it("CSP is locked down: no inline/eval scripts, no plugins, no framing", () => {
		expect(directives["script-src"]).toEqual(["'self'"]);
		expect(directives["default-src"]).toEqual(["'self'"]);
		expect(directives["object-src"]).toEqual(["'none'"]);
		expect(directives["frame-ancestors"]).toEqual(["'none'"]);
		expect(directives["base-uri"]).toEqual(["'self'"]);
		expect(directives["script-src"].join(" ")).not.toMatch(/unsafe/);
	});

	it("does not depend on Google Fonts (no render-blocking third-party CSS)", () => {
		expect(CSP).not.toMatch(/googleapis|gstatic/);
	});
});

// Patch the installed @openclaw/duckduckgo-plugin: when html.duckduckgo.com answers with a
// bot-detection challenge (it does for this machine), retry the same query on
// lite.duckduckgo.com, which still serves plain results. Idempotent; re-run after the plugin
// is reinstalled or updated (agents/openclaw/scripts/openclaw-apply.ps1 does this).
// Usage: node ddg-lite-fallback.mjs [pluginDir]   (default ~/.openclaw/extensions/duckduckgo)
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const MARK = "pipopiler-lite-fallback";
const dir = path.join(process.argv[2] ?? path.join(os.homedir(), ".openclaw", "extensions", "duckduckgo"), "dist", ".setup");
const file = fs.readdirSync(dir).find((f) => /^ddg-client-.*\.mjs$/.test(f));
if (!file) throw new Error(`ddg-client-*.mjs not found in ${dir}`);
const target = path.join(dir, file);
let src = fs.readFileSync(target, "utf8");
if (src.includes(MARK)) { console.log(`already patched: ${target}`); process.exit(0); }

function swap(from, to) {
  const n = src.split(from).length - 1;
  if (n !== 1) throw new Error(`expected 1 match, found ${n}: ${from.slice(0, 60)}`);
  src = src.replace(from, to);
}

swap('const DDG_HTML_ENDPOINT = "https://html.duckduckgo.com/html";',
  'const DDG_HTML_ENDPOINT = "https://html.duckduckgo.com/html";\n' +
  `const DDG_LITE_ENDPOINT = "https://lite.duckduckgo.com/lite/"; // ${MARK}`);
swap("const results = await withTrustedWebSearchEndpoint({", "let results = await withTrustedWebSearchEndpoint({");
swap('throw new Error("DuckDuckGo returned a bot-detection challenge.");',
  `return null; // ${MARK}: retry on the lite endpoint below`);
swap("\tparams.signal?.throwIfAborted();\n\tconst payload = {", `\tif (results === null) { // ${MARK}
		const liteUrl = new URL(DDG_LITE_ENDPOINT);
		liteUrl.searchParams.set("q", params.query);
		if (region) liteUrl.searchParams.set("kl", region);
		liteUrl.searchParams.set("kp", DDG_SAFE_SEARCH_PARAM[safeSearch]);
		results = await withTrustedWebSearchEndpoint({
			url: liteUrl.toString(),
			timeoutSeconds,
			signal: params.signal,
			init: { method: "GET", headers: { "User-Agent": DDG_USER_AGENT } }
		}, async (response) => {
			if (!response.ok) {
				const detail = (await readResponseText(response, { maxBytes: 64e3 })).text;
				throw new ProviderHttpError(\`DuckDuckGo lite search error (\${response.status}): \${detail || response.statusText}\`, { status: response.status });
			}
			const html = await readProviderTextResponse(response, "DuckDuckGo lite search");
			const links = [...html.matchAll(/<a\\b(?=[^>]*\\bclass=['"][^'"]*\\bresult-link\\b[^'"]*['"])([^>]*)>([\\s\\S]*?)<\\/a>/gi)];
			if (!links.length && /g-recaptcha|are you a human|challenge-form|name="challenge"|anomaly/i.test(html)) throw new Error("DuckDuckGo returned a bot-detection challenge (html and lite endpoints).");
			const out = [];
			for (let i = 0; i < links.length && out.length < count; i++) {
				const m = links[i];
				const rawUrl = /\\bhref=["']([^"']*)["']/i.exec(m[1] ?? "")?.[1] ?? "";
				const start = (m.index ?? 0) + m[0].length;
				const end = links[i + 1]?.index ?? html.length;
				const rawSnippet = /<td\\b[^>]*\\bclass=['"]result-snippet['"][^>]*>([\\s\\S]*?)<\\/td>/i.exec(html.slice(start, end))?.[1] ?? "";
				const title = decodeHtmlEntities$1(stripHtml(m[2] ?? ""));
				let resultUrl = decodeHtmlEntities$1(rawUrl);
				try {
					const u = new URL(resultUrl.startsWith("//") ? \`https:\${resultUrl}\` : resultUrl).searchParams.get("uddg");
					if (u) resultUrl = u;
				} catch {}
				if (/duckduckgo\\.com\\/y\\.js/.test(resultUrl)) continue; // sponsored
				if (title && resultUrl) out.push({ title, url: resultUrl, snippet: decodeHtmlEntities$1(stripHtml(rawSnippet)) });
			}
			return out;
		});
	}
	params.signal?.throwIfAborted();
	const payload = {`);

fs.writeFileSync(target, src);
console.log(`patched: ${target}`);

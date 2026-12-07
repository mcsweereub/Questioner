// Links in profiles come from scraped and third-party data (websites, news feeds, search
// results). Only plain web and mail links are ever rendered as links: anything else
// (javascript:, data:, file:, vbscript:...) would run or open inside the app.

const ALLOWED = new Set(["http:", "https:", "mailto:"]);

/** The URL if it is a safe http(s)/mailto link, otherwise undefined (render as plain text). */
export function safeUrl(url: unknown): string | undefined {
  if (typeof url !== "string") return undefined;
  const s = url.trim();
  if (!s || s.length > 2048) return undefined;
  try {
    const u = new URL(s);
    return ALLOWED.has(u.protocol) ? u.href : undefined;
  } catch {
    return undefined;
  }
}

/** A loopback http(s) origin (the app's own API), or undefined. */
export function loopbackOrigin(url: string | null | undefined): string | undefined {
  if (!url) return undefined;
  try {
    const u = new URL(url);
    const local = ["127.0.0.1", "localhost", "[::1]"].includes(u.hostname);
    return local && (u.protocol === "http:" || u.protocol === "https:") ? u.origin : undefined;
  } catch {
    return undefined;
  }
}

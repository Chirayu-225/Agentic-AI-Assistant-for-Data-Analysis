/**
 * lib/auth/address.ts — rules about addresses: which page may send a request, and where a redirect may lead.
 * Runs in middleware too, so it uses no Node-only code.
 */
import { isLoopback } from "@/lib/auth/config";

export const FOREIGN_REQUEST = "This request did not come from this app, so it was refused. Reload the page and try again.";

const READ_ONLY = new Set(["GET", "HEAD", "OPTIONS"]);

/**
 * True when a request that could change something does not come from this app's own pages. Browsers always send Origin
 * with such a request, so a missing one is refused too. This is what stops another program's page on a different localhost
 * port: cookies are shared between ports, and SameSite does not tell ports apart.
 */
export function isForeign(request: { method: string; headers: Headers }, appOrigin: string): boolean {
  return !READ_ONLY.has(request.method.toUpperCase()) && request.headers.get("origin") !== appOrigin;
}

/** A path inside this app to go to after sign-in. Anything else becomes the start page. */
export function safePath(raw: string | null | undefined): string {
  // A browser reads "//host", "/\host" and a tab or newline in between as another site.
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || /[\\\u0000-\u0020\u007f]/.test(raw)) return "/";
  try {
    const base = "http://inside.invalid";
    const url = new URL(raw, base);
    if (url.origin !== base || url.pathname.startsWith("//") || /^\/(api|signin)(\/|$)/.test(url.pathname)) return "/";
    return url.pathname + url.search + url.hash;
  } catch {
    return "/";
  }
}

/** The same for a whole address, as Auth.js passes it: kept only when it lies in this app. */
export function safeUrl(url: string, appOrigin: string): string {
  return appOrigin + safePath(url.startsWith(appOrigin + "/") ? url.slice(appOrigin.length) : url);
}

/**
 * Did the visitor type another name for this machine (127.0.0.1 instead of localhost)? The sign-in cookie and the address
 * Google and GitHub return to belong to one host name, so such a visitor is sent on (app/own-address/route.ts).
 */
export function isOtherName(host: string | null, appOrigin: string): boolean {
  const own = new URL(appOrigin);
  if (!host || host.toLowerCase() === own.host) return false;
  try {
    const asked = new URL(`${own.protocol}//${host}`);
    return isLoopback(asked.hostname) && isLoopback(own.hostname) && asked.port === own.port;
  } catch {
    return false;
  }
}

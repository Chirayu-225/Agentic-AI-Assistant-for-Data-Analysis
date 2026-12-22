/**
 * lib/auth/cookie.ts — the sign-in cookie. It is encrypted with NEXTAUTH_SECRET and holds two random ids, the session's and
 * the account's, which the backend needs together. No name, no email, nothing from Google or GitHub.
 *
 * How long a session lasts is decided by the backend (7 days without use, 30 at most). The cookie only has to outlive it.
 * Runs in middleware too, so it uses no Node-only code.
 */
import { decode } from "next-auth/jwt";
import { NextResponse } from "next/server";
import { authSettings, type AuthSettings } from "@/lib/auth/config";
import type { SessionClaim } from "@/lib/auth/backend";

export const COOKIE_SECONDS = 30 * 24 * 60 * 60;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export function sessionCookie(settings: Pick<AuthSettings, "appOrigin">) {
  const secure = settings.appOrigin.startsWith("https://");
  return {
    name: `${secure ? "__Secure-" : ""}next-auth.session-token`,
    options: { httpOnly: true, sameSite: "lax" as const, path: "/", secure },
  };
}

/** The answer to a browser that is now signed out: its cookie is taken away. `message` is a key of lib/auth/messages.ts. */
export function signedOutResponse(message: string): NextResponse {
  const response = NextResponse.json({ success: true, message });
  const settings = authSettings();
  if (settings) {
    const { name, options } = sessionCookie(settings);
    response.cookies.set(name, "", { ...options, maxAge: 0 });
  }
  return response;
}

/** What the cookie says, or null when it is missing, altered, expired or from another key. */
export async function readCookie(value: string | undefined, settings: AuthSettings): Promise<SessionClaim | null> {
  if (!value) return null;
  try {
    const token = await decode({ token: value, secret: settings.cookieSecret });
    const { uid, sid } = (token ?? {}) as { uid?: unknown; sid?: unknown };
    const whole = typeof uid === "string" && UUID.test(uid) && typeof sid === "string" && sid.length >= 20;
    return whole ? { userId: uid, sessionId: sid } : null;
  } catch {
    return null;
  }
}

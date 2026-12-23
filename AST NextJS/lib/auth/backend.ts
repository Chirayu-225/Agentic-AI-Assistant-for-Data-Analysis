/**
 * lib/auth/backend.ts — calls to the Python service that are about a user. Server only.
 *
 * Every call carries two proofs: the service secret (this is our web app) and a token signed for this one call (which user
 * it is for). The token names the user and session, is good for one path and 60 seconds, and is checked in
 * "AST 2.0/auth/assertion.py".
 *
 * Every function that calls for a user takes that user as its first argument, and only requireUser() can make one. A route
 * that forgets to ask who is calling does not compile. lib/pythonClient.ts builds on fetchAs() and has no other way out.
 */
import { createHash } from "node:crypto";
import { SignJWT } from "jose";
import type { AuthSettings } from "@/lib/auth/config";

declare const proven: unique symbol;

/** A user whose session the backend has just confirmed. Made only in lib/auth/session.ts. */
export interface SignedInUser {
  readonly [proven]: true;
  readonly userId: string;
  readonly sessionId: string;
  readonly email: string;
  readonly providers: readonly LinkedProvider[];
  readonly aiCalls: AiCalls | null; // null: the backend did not say
  readonly isAdmin: boolean; // for what the page offers. Whether something is allowed is decided by the backend
}

/** Today's AI calls of this user, a UTC day. No limit: null. */
export interface AiCalls {
  used: number;
  limit: number | null;
}

/** What requireUser() hands to a route: the user, and the settings that sign for them. */
export interface SignedIn {
  readonly user: SignedInUser;
  readonly settings: AuthSettings;
  readonly workspace: string; // the one the page asks for, "" for the personal one. The backend decides whether it may
}

export interface LinkedProvider {
  provider: "google" | "github";
  email: string | null;
  linkedAt: string;
}

/** Who a request says it is from, read from the cookie and not confirmed yet. */
export interface SessionClaim {
  userId: string;
  sessionId: string;
}

export interface ProviderReport {
  provider: "google" | "github";
  providerAccountId: string;
  displayName: string;
  emails: { email: string; verified: boolean; primary: boolean }[];
}

const TIMEOUT_MS = 15_000;

/** Sends one request to the backend with both proofs. The token is for this path and is checked when the request arrives.
 *  A search after the path ("?search=...") is not part of what is signed. */
async function send(
  settings: AuthSettings,
  path: string,
  audience: string,
  claims: Record<string, string>,
  init: RequestInit & { headers?: Record<string, string> },
): Promise<Response> {
  const base = process.env.PYTHON_SERVICE_URL?.replace(/\/+$/, "");
  if (!base) throw new Error("the analysis service address is not set");
  const now = Math.floor(Date.now() / 1000);
  const token = await new SignJWT({ ...claims, path: path.split("?")[0] })
    .setProtectedHeader({ alg: "HS256" })
    .setIssuer("ast-web")
    .setAudience(audience)
    .setIssuedAt(now)
    .setExpirationTime(now + 60)
    .sign(new TextEncoder().encode(settings.assertionSecret));
  return fetch(base + path, {
    ...init,
    headers: { ...init.headers, "X-Service-Secret": process.env.PYTHON_SERVICE_SECRET ?? "", "X-User-Assertion": token },
    cache: "no-store",
  });
}

function call(
  settings: AuthSettings,
  method: "GET" | "POST",
  path: string,
  body: string | null,
  audience: string,
  claims: Record<string, string>,
): Promise<Response> {
  const headers: Record<string, string> = body === null ? {} : { "Content-Type": "application/json" };
  return send(settings, path, audience, claims, { method, headers, body, signal: AbortSignal.timeout(TIMEOUT_MS) });
}

/** Any request for the signed-in user: the only door to the analysis routes. */
export function fetchAs(who: SignedIn, path: string, init: RequestInit & { headers?: Record<string, string> }): Promise<Response> {
  const headers = who.workspace ? { ...(init.headers as Record<string, string>), "X-Workspace": who.workspace } : init.headers;
  return send(who.settings, path, "ast-backend", { sub: who.user.userId, sid: who.user.sessionId }, { ...init, headers });
}

/** For lib/auth/session.ts, which turns the answer into a SignedInUser. */
export function askWhoThisIs(settings: AuthSettings, claim: SessionClaim): Promise<Response> {
  return call(settings, "GET", "/me", null, "ast-backend", { sub: claim.userId, sid: claim.sessionId });
}

export function callBackendAs(user: SignedInUser, settings: AuthSettings, path: string, body: unknown): Promise<Response> {
  return call(settings, "POST", path, JSON.stringify(body), "ast-backend", { sub: user.userId, sid: user.sessionId });
}

/** Ends one session without asking first whether it is still open. Used when Auth.js itself signs a browser out. */
export async function endSession(settings: AuthSettings, claim: SessionClaim): Promise<void> {
  await call(settings, "POST", "/auth/sign-out", "{}", "ast-backend", { sub: claim.userId, sid: claim.sessionId });
}

export type SignInOutcome = ({ ok: true } & SessionClaim) | { ok: false; message: string };

/**
 * Passes on what Google or GitHub said. The backend decides which account it is, or refuses. The token covers the body, so
 * the report cannot be changed on the way.
 */
export async function reportSignIn(
  settings: AuthSettings,
  report: ProviderReport,
  refusal: (code: string) => string,
): Promise<SignInOutcome> {
  const body = JSON.stringify(report);
  let res: Response;
  try {
    const sum = createHash("sha256").update(body).digest("hex");
    res = await call(settings, "POST", "/auth/sign-in", body, "ast-backend-sign-in", { body: sum });
  } catch {
    return { ok: false, message: "service" };
  }
  const data = (await res.json().catch(() => ({}))) as {
    success?: boolean;
    userId?: string;
    sessionId?: string;
    code?: string;
    detail?: string;
  };
  if (res.ok && data.success && data.userId && data.sessionId) return { ok: true, userId: data.userId, sessionId: data.sessionId };
  if (res.ok && data.code) return { ok: false, message: refusal(data.code) };
  console.error(`[auth] the analysis service refused a sign-in report (${res.status})`);
  if (res.status === 503) return { ok: false, message: data.detail?.startsWith("Sign-in is not set up") ? "not-set-up" : "database" };
  return { ok: false, message: "failed" };
}

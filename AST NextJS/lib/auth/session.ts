/**
 * lib/auth/session.ts — who is this request from? Server only.
 *
 *   requireUser()      for route handlers: the user, or the finished response to send back
 *   requirePageUser()  for pages: the user, or a redirect to the sign-in page
 *
 * Both ask the backend every time, so a session that was ended, has expired or was not used for 7 days stops working at
 * once, whatever the cookie says. Middleware only looks at the cookie: it is the first check, never the only one.
 */
import { cache } from "react";
import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";
import { NextResponse } from "next/server";
import { authSettings, type AuthSettings } from "@/lib/auth/config";
import { askWhoThisIs, type AiCalls, type LinkedProvider, type SignedIn, type SignedInUser } from "@/lib/auth/backend";
import { readCookie, sessionCookie } from "@/lib/auth/cookie";
import { WORKSPACE_HEADER, workspaceId } from "@/lib/workspaceAddress";
import { ACCOUNT_PAUSED, DATABASE_DOWN, NOT_SET_UP, SERVICE_DOWN, SIGNED_OUT, tooManyRequests } from "@/lib/auth/messages";

const CLOSED = { database: DATABASE_DOWN, service: SERVICE_DOWN, "not-set-up": NOT_SET_UP, paused: ACCOUNT_PAUSED } as const;

export type Who =
  | ({ state: "active" } & SignedIn)
  | { state: "signed-out" | "ended" }
  | { state: "busy"; wait: number }
  | { state: keyof typeof CLOSED };

async function look(): Promise<Who> {
  const settings = authSettings();
  if (!settings) return { state: "not-set-up" };
  const claim = await readCookie((await cookies()).get(sessionCookie(settings).name)?.value, settings);
  if (!claim) return { state: "signed-out" };
  let res: Response;
  try {
    res = await askWhoThisIs(settings, claim);
  } catch (err) {
    console.error(`[auth] the analysis service could not be reached: ${(err as Error).name}`);
    return { state: "service" };
  }
  const data = (await res.json().catch(() => ({}))) as { email?: string; providers?: LinkedProvider[]; aiCalls?: AiCalls; isAdmin?: boolean; detail?: string };
  if (res.ok && data.email) {
    const user = { ...claim, email: data.email, providers: data.providers ?? [], aiCalls: data.aiCalls ?? null, isAdmin: data.isAdmin === true } as unknown as SignedInUser;
    return { state: "active", settings, user, workspace: workspaceId((await headers()).get(WORKSPACE_HEADER)) };
  }
  if (res.status === 401 && data.detail === SIGNED_OUT) return { state: "ended" };
  if (res.status === 403 && data.detail === ACCOUNT_PAUSED) return { state: "paused" };
  if (res.status === 429) return { state: "busy", wait: Number(res.headers.get("Retry-After")) || 30 };
  if (res.status === 503) return { state: data.detail === NOT_SET_UP ? "not-set-up" : "database" };
  console.error(`[auth] the analysis service did not accept the web app (${res.status})`);
  return { state: "service" };
}

/** Asked once per page, however many components need it. */
export const whoIsThis = cache(look);

export async function requireUser(): Promise<SignedIn | NextResponse> {
  const who = await look();
  if (who.state === "active") return who;
  if (who.state === "signed-out" || who.state === "ended") {
    return NextResponse.json({ success: false, error: SIGNED_OUT }, { status: 401 });
  }
  if (who.state === "busy") {
    return NextResponse.json({ success: false, error: tooManyRequests(who.wait) }, { status: 429, headers: { "Retry-After": String(who.wait) } });
  }
  return NextResponse.json({ success: false, error: CLOSED[who.state] }, { status: who.state === "paused" ? 403 : 503 });
}

/** The user, or the sentence to show instead of the page. Signed out: goes to the sign-in page and does not return. */
export async function requirePageUser(): Promise<SignedIn | { closed: string }> {
  const who = await whoIsThis();
  if (who.state === "active") return who;
  if (who.state === "busy") return { closed: tooManyRequests(who.wait) };
  if (who.state !== "signed-out" && who.state !== "ended") return { closed: CLOSED[who.state] };
  const query = new URLSearchParams(who.state === "ended" ? { message: "session-ended" } : {});
  query.set("callbackUrl", (await headers()).get("x-ast-path") ?? "/"); // set by middleware
  redirect(`/signin?${query}`);
}

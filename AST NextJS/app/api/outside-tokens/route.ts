/**
 * app/api/outside-tokens/route.ts — access tokens for AI programs outside of this app. GET lists the person's own, POST makes one for
 * the open workspace. The answer to POST is the only one that holds the token, so nothing may keep it.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { bridgePlace } from "@/lib/bridgePlace";
import { OUTSIDE_RIGHTS } from "@/lib/outside";
import { INCOMPLETE_REQUEST, listOutsidePrograms, makeOutsideToken, upstreamErrorResponse } from "@/lib/pythonClient";

const NOT_KEPT = { headers: { "Cache-Control": "no-store" } };

export async function GET() {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json({ ...(await listOutsidePrograms(who)), bridge: bridgePlace() }, NOT_KEPT);
  } catch (err) {
    return upstreamErrorResponse(err, "The list could not be loaded");
  }
}

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const asked = body?.rights;
  const rights = Array.isArray(asked) ? OUTSIDE_RIGHTS.map((r) => r.value).filter((r) => asked.includes(r)) : [];
  if (typeof body?.name !== "string" || typeof body.days !== "number" || !Number.isInteger(body.days)) {
    return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    return NextResponse.json(await makeOutsideToken(who, body.name, rights, body.days), NOT_KEPT);
  } catch (err) {
    return upstreamErrorResponse(err, "The access token could not be made");
  }
}

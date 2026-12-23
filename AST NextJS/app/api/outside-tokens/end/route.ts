/** app/api/outside-tokens/end/route.ts — ends one of the person's own access tokens, at once. */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { endOutsideToken, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  if (typeof body?.id !== "string") return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await endOutsideToken(who, body.id));
  } catch (err) {
    return upstreamErrorResponse(err, "The access could not be ended");
  }
}

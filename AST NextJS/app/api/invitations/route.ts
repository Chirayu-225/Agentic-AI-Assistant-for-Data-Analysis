/**
 * app/api/invitations/route.ts — POST { id, accept }: joins a team, or declines the invitation to it.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { answerInvitation, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as { id?: unknown; accept?: unknown } | null;
  if (typeof body?.id !== "string" || body.id.length > 64 || typeof body.accept !== "boolean") {
    return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    return NextResponse.json(await answerInvitation(who, body.id, body.accept));
  } catch (err) {
    return upstreamErrorResponse(err, "The invitation could not be answered");
  }
}

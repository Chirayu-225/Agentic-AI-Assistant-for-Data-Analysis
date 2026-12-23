/**
 * app/api/workspaces/route.ts — POST { name } creates a team, whose first owner is the signed-in person.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { createTeam, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as { name?: unknown } | null;
  if (typeof body?.name !== "string" || body.name.length > 200) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await createTeam(who, body.name));
  } catch (err) {
    return upstreamErrorResponse(err, "The team could not be created");
  }
}

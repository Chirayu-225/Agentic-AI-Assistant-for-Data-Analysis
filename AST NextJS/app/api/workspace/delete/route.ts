/**
 * app/api/workspace/delete/route.ts — GET counts what deleting the open team removes, POST { name } deletes it for everybody. The
 * name is compared by the backend.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { deleteTeam, getTeamDeletion, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";

export async function GET() {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await getTeamDeletion(who));
  } catch (err) {
    return upstreamErrorResponse(err, "The team could not be counted");
  }
}

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const name = ((await request.json().catch(() => null)) as { name?: unknown } | null)?.name;
  if (typeof name !== "string" || name.length > 200) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await deleteTeam(who, name));
  } catch (err) {
    return upstreamErrorResponse(err, "The team could not be deleted completely yet");
  }
}

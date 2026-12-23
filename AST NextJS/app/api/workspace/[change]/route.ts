/**
 * app/api/workspace/[change]/route.ts — one change to the open team: rename, invite, withdraw, role or remove. Whether the
 * signed-in person may do it is decided by the database.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { changeTeam, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";
import { TEAM_CHANGES } from "@/lib/teams";

export async function POST(request: NextRequest, { params }: { params: Promise<{ change: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const asked = (await params).change;
  const change = TEAM_CHANGES.find((c) => c === asked);
  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const given = Object.entries(body ?? {}).filter((e): e is [string, string] => ["name", "email", "role", "id", "person"].includes(e[0]) && typeof e[1] === "string");
  if (!change || given.length === 0 || given.some(([, v]) => v.length > 320)) {
    return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    return NextResponse.json(await changeTeam(who, change, Object.fromEntries(given)));
  } catch (err) {
    return upstreamErrorResponse(err, "The team could not be changed");
  }
}

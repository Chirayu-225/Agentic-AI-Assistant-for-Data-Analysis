/**
 * app/api/workspace/route.ts — the open workspace with its members, and for an owner its open invitations.
 */
import { NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { getWorkspace, upstreamErrorResponse } from "@/lib/pythonClient";

export async function GET() {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await getWorkspace(who));
  } catch (err) {
    return upstreamErrorResponse(err, "The team could not be loaded");
  }
}

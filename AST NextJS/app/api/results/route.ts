/**
 * app/api/results/route.ts — the signed-in user's Auto-Analyze reports and join results only, with the same filters as /api/history.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { listResults, listQuery, upstreamErrorResponse } from "@/lib/pythonClient";

export async function GET(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await listResults(who, listQuery(request.nextUrl.searchParams)));
  } catch (err) {
    return upstreamErrorResponse(err, "Your saved answers could not be listed");
  }
}

/**
 * app/api/history/route.ts — everything the signed-in user was answered, the newest first. ?kind= picks a tab, ?search= looks in the questions and dataset names.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { listHistory, listQuery, upstreamErrorResponse } from "@/lib/pythonClient";

export async function GET(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await listHistory(who, listQuery(request.nextUrl.searchParams)));
  } catch (err) {
    return upstreamErrorResponse(err, "Your saved answers could not be listed");
  }
}

/**
 * app/api/my-activity/route.ts — what the signed-in user did, in plain words, the newest first. ?search= looks in the text and the file names.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { listActivity, listQuery, upstreamErrorResponse } from "@/lib/pythonClient";

export async function GET(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await listActivity(who, listQuery(request.nextUrl.searchParams)));
  } catch (err) {
    return upstreamErrorResponse(err, "Your activity could not be listed");
  }
}

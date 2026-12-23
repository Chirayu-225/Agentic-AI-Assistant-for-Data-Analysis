/**
 * app/api/service/[part]/route.ts — one part of the administrator's page: service, people or jobs. Whether the signed-in person is an
 * administrator is decided by the backend and its database.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { getServicePart, INCOMPLETE_REQUEST, listQuery, upstreamErrorResponse } from "@/lib/pythonClient";
import { SERVICE_PARTS } from "@/lib/service";

export async function GET(request: NextRequest, { params }: { params: Promise<{ part: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const asked = (await params).part;
  const part = SERVICE_PARTS.find((p) => p === asked);
  if (!part) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await getServicePart(who, part, part === "people" ? listQuery(request.nextUrl.searchParams) : ""));
  } catch (err) {
    return upstreamErrorResponse(err, "The figures could not be loaded");
  }
}

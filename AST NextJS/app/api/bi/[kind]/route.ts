/**
 * app/api/bi/[kind]/route.ts — the list of regular tables (and what lib/bi.ts names beside them), and a new one.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { biKind, offered } from "@/lib/bi";
import { bodyOf, callBi, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";

type Address = { params: Promise<{ kind: string }> };

export async function GET(request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const kind = biKind((await params).kind);
  if (!kind || !offered(kind).list.includes("GET")) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 404 });
  try {
    return NextResponse.json(await callBi(who, "GET", [kind], null, request.nextUrl.searchParams));
  } catch (err) {
    return upstreamErrorResponse(err, "This list could not be read");
  }
}

export async function POST(request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const kind = biKind((await params).kind);
  if (!kind || !offered(kind).list.includes("POST")) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 404 });
  const body = await bodyOf(request);
  if (!body) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await callBi(who, "POST", [kind], body));
  } catch (err) {
    return upstreamErrorResponse(err, `This ${offered(kind).what} could not be saved`);
  }
}

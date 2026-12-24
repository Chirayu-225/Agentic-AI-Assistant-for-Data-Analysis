/**
 * app/api/bi/[kind]/[id]/route.ts — one of them (GET), a change to it (PATCH), and what is asked before there is one (POST, where the
 * last part is a name from lib/bi.ts, not an id).
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { biKind, offered } from "@/lib/bi";
import { bodyOf, callBi, idOrNone, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";

type Address = { params: Promise<{ kind: string; id: string }> };

export async function GET(request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const asked = await params;
  const kind = biKind(asked.kind);
  if (!kind || !offered(kind).item.includes("GET")) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 404 });
  try {
    return NextResponse.json(await callBi(who, "GET", [kind, idOrNone(asked.id)], null, request.nextUrl.searchParams));
  } catch (err) {
    return upstreamErrorResponse(err, `This ${offered(kind).what} could not be read`);
  }
}

export async function PATCH(request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const asked = await params;
  const kind = biKind(asked.kind);
  if (!kind || !offered(kind).item.includes("PATCH")) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 404 });
  const body = await bodyOf(request);
  if (!body) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await callBi(who, "PATCH", [kind, idOrNone(asked.id)], body));
  } catch (err) {
    return upstreamErrorResponse(err, `This ${offered(kind).what} could not be changed`);
  }
}

export async function POST(request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const asked = await params;
  const kind = biKind(asked.kind);
  const action = kind && offered(kind).actions.find((a) => a === asked.id);
  if (!kind || !action) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 404 });
  const body = await bodyOf(request);
  if (!body) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await callBi(who, "POST", [kind, action], body));
  } catch (err) {
    return upstreamErrorResponse(err, "That did not work");
  }
}

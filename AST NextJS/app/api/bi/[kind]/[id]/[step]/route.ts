/**
 * app/api/bi/[kind]/[id]/[step]/route.ts — something about one of them. Which steps there are, and which only read, is in lib/bi.ts.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { biKind, offered } from "@/lib/bi";
import { bodyOf, callBi, idOrNone, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";

type Address = { params: Promise<{ kind: string; id: string; step: string }> };

export async function GET(request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const { kind: name, id, step } = await params;
  const kind = biKind(name);
  if (!kind || !Object.hasOwn(offered(kind).steps, step) || offered(kind).steps[step] !== "GET") return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 404 });
  try {
    return NextResponse.json(await callBi(who, "GET", [kind, idOrNone(id), step], null, request.nextUrl.searchParams));
  } catch (err) {
    return upstreamErrorResponse(err, `This ${offered(kind).what} could not be read`);
  }
}

export async function POST(request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const { kind: name, id, step } = await params;
  const kind = biKind(name);
  if (!kind || !Object.hasOwn(offered(kind).steps, step) || offered(kind).steps[step] !== "POST") return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 404 });
  const body = await bodyOf(request);
  if (!body) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await callBi(who, "POST", [kind, idOrNone(id), step], body));
  } catch (err) {
    return upstreamErrorResponse(err, `This ${offered(kind).what} could not be changed`);
  }
}

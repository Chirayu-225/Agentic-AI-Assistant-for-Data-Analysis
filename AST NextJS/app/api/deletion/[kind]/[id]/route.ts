/**
 * app/api/deletion/[kind]/[id]/route.ts — GET says what deleting an item takes with it, DELETE deletes it.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { isKind, KINDS } from "@/lib/deletion";
import { deleteItem, getDeletion, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";

type Address = { params: Promise<{ kind: string; id: string }> };

export async function GET(_request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const { kind, id } = await params;
  if (!isKind(kind)) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 404 });
  try {
    return NextResponse.json(await getDeletion(who, kind, id));
  } catch (err) {
    return upstreamErrorResponse(err, `This ${KINDS[kind]} could not be looked up`);
  }
}

export async function DELETE(_request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const { kind, id } = await params;
  if (!isKind(kind)) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 404 });
  try {
    return NextResponse.json(await deleteItem(who, kind, id));
  } catch (err) {
    return upstreamErrorResponse(err, `This ${KINDS[kind]} could not be deleted`);
  }
}

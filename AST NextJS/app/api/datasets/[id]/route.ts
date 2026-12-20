/**
 * app/api/datasets/[id]/route.ts — one dataset with its versions, and a new name for it.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { getDataset, renameDataset, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

type Address = { params: Promise<{ id: string }> };

export async function GET(_request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await getDataset(who, (await params).id));
  } catch (err) {
    return upstreamErrorResponse(err, "This dataset could not be read");
  }
}

export async function PATCH(request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const name = body?.name;
  if (typeof name !== "string" || name.length > 1000) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await renameDataset(who, (await params).id, name));
  } catch (err) {
    return upstreamErrorResponse(err, "This dataset could not be renamed");
  }
}

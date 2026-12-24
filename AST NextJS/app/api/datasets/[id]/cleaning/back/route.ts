/**
 * app/api/datasets/[id]/cleaning/back/route.ts — an earlier version of a dataset becomes the one in use again.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { goBackInCleaning, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

const isNumber = (v: unknown): v is number => Number.isInteger(v) && (v as number) >= 1 && (v as number) <= 1_000_000;

export async function POST(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as { version?: unknown; instead?: unknown } | null;
  if (!body || !isNumber(body.version) || !isNumber(body.instead)) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await goBackInCleaning(who, (await params).id, body.version, body.instead));
  } catch (err) {
    return upstreamErrorResponse(err, "That version could not be used");
  }
}

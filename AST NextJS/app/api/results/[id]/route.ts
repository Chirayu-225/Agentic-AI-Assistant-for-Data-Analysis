/**
 * app/api/results/[id]/route.ts — one saved Auto-Analyze report or join result, as it was. Nothing is computed again.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { getResult, upstreamErrorResponse } from "@/lib/pythonClient";

export async function GET(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await getResult(who, (await params).id));
  } catch (err) {
    return upstreamErrorResponse(err, "This saved answer could not be opened");
  }
}

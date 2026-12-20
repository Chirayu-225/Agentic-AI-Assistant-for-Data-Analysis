/**
 * app/api/history/[id]/route.ts — one saved answer to a question or a follow-up, as it was. Nothing is computed again.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { getAnswer, upstreamErrorResponse } from "@/lib/pythonClient";

export async function GET(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await getAnswer(who, (await params).id));
  } catch (err) {
    return upstreamErrorResponse(err, "This saved answer could not be opened");
  }
}

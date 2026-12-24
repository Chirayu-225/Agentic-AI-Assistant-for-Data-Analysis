/**
 * app/api/datasets/[id]/cleaning/help/route.ts — the one AI call about the open questions of a cleaning.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { askAboutCleaning, upstreamErrorResponse } from "@/lib/pythonClient";

export async function POST(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await askAboutCleaning(who, (await params).id));
  } catch (err) {
    return upstreamErrorResponse(err, "The AI could not be asked");
  }
}

/**
 * app/api/rag/index/route.ts — starts indexing an already-uploaded document and returns at once with a job id.
 * The page then asks app/api/rag/index/status how it is going.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { startIndexing, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const { fileUrl, filename, again } = body ?? {};
  if (typeof fileUrl !== "string" || typeof filename !== "string") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    return NextResponse.json(await startIndexing(who, { fileUrl, filename, again: again === true }));
  } catch (err) {
    return upstreamErrorResponse(err, "Indexing service unavailable");
  }
}

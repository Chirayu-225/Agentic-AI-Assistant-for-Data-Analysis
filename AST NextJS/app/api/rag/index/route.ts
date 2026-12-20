/**
 * app/api/rag/index/route.ts — starts indexing an already-uploaded document and returns at once with a job id.
 * The page then asks app/api/rag/index/status how it is going.
 */

import { NextRequest, NextResponse } from "next/server";
import { startIndexing, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const { fileUrl, filename, sessionId } = body ?? {};
  if (typeof fileUrl !== "string" || typeof filename !== "string" || typeof sessionId !== "string") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    return NextResponse.json(await startIndexing({ fileUrl, filename, sessionId }));
  } catch (err) {
    return upstreamErrorResponse(err, "Indexing service unavailable");
  }
}

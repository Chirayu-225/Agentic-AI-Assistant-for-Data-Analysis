/**
 * app/api/rag/index/cancel/route.ts — takes a document out of the queue, or stops indexing it.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { cancelIndexing, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const { jobId } = body ?? {};
  if (typeof jobId !== "string") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    return NextResponse.json(await cancelIndexing(who, { jobId }));
  } catch (err) {
    return upstreamErrorResponse(err, "Indexing service unavailable");
  }
}

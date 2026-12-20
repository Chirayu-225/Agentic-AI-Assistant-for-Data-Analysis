/**
 * app/api/rag/insights/route.ts — auto-extracted ranked insights for an
 * already-indexed document, no query needed. Mirrors the other RAG routes.
 */

import { NextRequest, NextResponse } from "next/server";
import { getDocumentInsights, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const body = await request.json().catch(() => null);

  if (!body || typeof body !== "object") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }

  const { docId, filename } = body as Record<string, unknown>;

  if (typeof docId !== "string" || typeof filename !== "string") {
    return NextResponse.json(
      { error: INCOMPLETE_REQUEST },
      { status: 400 }
    );
  }

  try {
    const result = await getDocumentInsights({ docId, filename });
    return NextResponse.json(result);
  } catch (err) {
    return upstreamErrorResponse(err, "Insights service unavailable");
  }
}

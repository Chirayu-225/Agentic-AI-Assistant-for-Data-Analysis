/**
 * app/api/rag/query/route.ts — asks a question about an already-indexed
 * document. Mirrors app/api/analyze/route.ts.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { queryDocument, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = await request.json().catch(() => null);

  if (!body || typeof body !== "object") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }

  const { docId, filename, query } = body as Record<string, unknown>;

  if (
    typeof docId !== "string" ||
    typeof filename !== "string" ||
    typeof query !== "string"
  ) {
    return NextResponse.json(
      { error: INCOMPLETE_REQUEST },
      { status: 400 }
    );
  }

  if (!query.trim()) {
    return NextResponse.json({ error: "Type a question first." }, { status: 400 });
  }

  try {
    const result = await queryDocument(who, { docId, filename, query });
    return NextResponse.json(result);
  } catch (err) {
    return upstreamErrorResponse(err, "Query service unavailable");
  }
}

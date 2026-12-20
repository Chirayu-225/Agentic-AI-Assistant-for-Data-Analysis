/**
 * app/api/clean/route.ts — runs the cleaning engine and returns a
 * before/after report, making the cleaning step visible instead of the
 * silent pre-pass it was before. Mirrors app/api/analyze/route.ts.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { getCleaningReport, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = await request.json().catch(() => null);

  if (!body || typeof body !== "object") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }

  const { fileUrl, filename } = body as Record<string, unknown>;

  if (typeof fileUrl !== "string" || typeof filename !== "string") {
    return NextResponse.json(
      { error: INCOMPLETE_REQUEST },
      { status: 400 }
    );
  }

  try {
    const result = await getCleaningReport(who, { fileUrl, filename });
    return NextResponse.json(result);
  } catch (err) {
    return upstreamErrorResponse(err, "Cleaning service unavailable");
  }
}

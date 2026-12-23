/**
 * app/api/auto-analyze/route.ts — puts Auto-Analyze into the queue and returns the job's id at once
 * (app/api/jobs/status tells how it goes). It is the proactive dataset
 * intelligence pipeline: up to 5 ranked business insights (each with a
 * concrete action) plus up to 3 charts chosen specifically to make those
 * insights visible at a glance. Explicitly separate from any automatic
 * post-upload step — like /api/clean/agent, this costs several real LLM
 * calls, so the user should knowingly opt in via the button rather than
 * have it fire silently on every upload.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { startAutoAnalyze, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = await request.json().catch(() => null);

  if (!body || typeof body !== "object") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }

  const { fileUrl, filename } = body as Record<string, unknown>;

  if (
    typeof fileUrl !== "string" ||
    typeof filename !== "string"
  ) {
    return NextResponse.json(
      { error: INCOMPLETE_REQUEST },
      { status: 400 }
    );
  }

  try {
    const result = await startAutoAnalyze(who, { fileUrl, filename });
    return NextResponse.json(result);
  } catch (err) {
    return upstreamErrorResponse(err, "Auto-analyze service unavailable");
  }
}

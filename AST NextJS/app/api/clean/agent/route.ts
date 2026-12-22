/**
 * app/api/clean/agent/route.ts — puts the Data Quality Agent into the queue and returns the job's id at once
 * (app/api/jobs/status tells how it goes). It is the LLM-driven cleaning agent
 * for nulls rule-based cleaning couldn't resolve. Explicitly separate
 * from /api/clean (which is free, instant, deterministic) since this
 * costs a real LLM call and isn't perfectly deterministic — the user
 * should knowingly opt in, not have it run automatically.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { startCleaningAgent, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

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
    const result = await startCleaningAgent(who, { fileUrl, filename });
    return NextResponse.json(result);
  } catch (err) {
    return upstreamErrorResponse(err, "Cleaning agent service unavailable");
  }
}

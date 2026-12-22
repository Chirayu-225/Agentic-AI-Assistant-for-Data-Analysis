/**
 * app/api/jobs/status/route.ts — how Auto-Analyze or the Data Quality Agent is going, and what it answered. The page asks every two seconds.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { jobStatus, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const { jobId } = body ?? {};
  if (typeof jobId !== "string") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    return NextResponse.json(await jobStatus(who, { jobId }));
  } catch (err) {
    return upstreamErrorResponse(err, "Analysis service unavailable");
  }
}

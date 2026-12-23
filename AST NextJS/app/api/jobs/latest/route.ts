/**
 * app/api/jobs/latest/route.ts — what runs for a dataset, and what was finished while the page was closed.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { latestJobs, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const { fileUrl, filename } = body ?? {};
  if (typeof fileUrl !== "string" || typeof filename !== "string") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    return NextResponse.json(await latestJobs(who, { fileUrl, filename }));
  } catch (err) {
    return upstreamErrorResponse(err, "Analysis service unavailable");
  }
}

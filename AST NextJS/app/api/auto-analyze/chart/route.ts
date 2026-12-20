/**
 * app/api/auto-analyze/chart/route.ts — "Redo analysis" on one Auto-Analyze chart that could not be drawn.
 * Draws that chart only; the other charts and the insights are not touched.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { redoChart, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = await request.json().catch(() => null);
  if (!body || typeof body !== "object") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  const { fileUrl, filename, title, spec, why, reportId } = body as Record<string, unknown>;
  if ([fileUrl, filename, title, spec].some((v) => typeof v !== "string")) {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    const result = await redoChart(who, {
      fileUrl: fileUrl as string,
      filename: filename as string,
      title: title as string,
      spec: spec as string,
      why: typeof why === "string" ? why : "",
      reportId: typeof reportId === "string" ? reportId : "",
    });
    return NextResponse.json(result);
  } catch (err) {
    return upstreamErrorResponse(err, "Chart service unavailable");
  }
}

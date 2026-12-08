/**
 * app/api/auto-analyze/chart/route.ts — "Redo analysis" on one Auto-Analyze chart that could not be drawn.
 * Draws that chart only; the other charts and the insights are not touched.
 */

import { NextRequest, NextResponse } from "next/server";
import { redoChart, upstreamErrorResponse } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const body = await request.json().catch(() => null);
  if (!body || typeof body !== "object") {
    return NextResponse.json({ error: "Invalid request body" }, { status: 400 });
  }
  const { fileUrl, filename, sessionId, title, spec, why } = body as Record<string, unknown>;
  if ([fileUrl, filename, sessionId, title, spec].some((v) => typeof v !== "string")) {
    return NextResponse.json({ error: "fileUrl, filename, sessionId, title and spec are required" }, { status: 400 });
  }
  try {
    const result = await redoChart({
      fileUrl: fileUrl as string,
      filename: filename as string,
      sessionId: sessionId as string,
      title: title as string,
      spec: spec as string,
      why: typeof why === "string" ? why : "",
    });
    return NextResponse.json(result);
  } catch (err) {
    return upstreamErrorResponse(err, "Chart service unavailable");
  }
}

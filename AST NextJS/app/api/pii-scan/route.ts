/**
 * app/api/pii-scan/route.ts — personal-data report for one dataset, used by the Join Datasets tab
 * (which never profiles a dataset, so it would otherwise never see one). Counts and percentages
 * only; see pii_redaction.scan_dataframe. Mirrors app/api/profile/route.ts.
 */

import { NextRequest, NextResponse } from "next/server";
import { scanPii, upstreamErrorResponse } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const body = await request.json().catch(() => null);

  if (!body || typeof body !== "object") {
    return NextResponse.json({ error: "Invalid request body" }, { status: 400 });
  }

  const { fileUrl, filename, sessionId } = body as Record<string, unknown>;

  if (typeof fileUrl !== "string" || typeof filename !== "string") {
    return NextResponse.json({ error: "fileUrl and filename are both required strings" }, { status: 400 });
  }

  try {
    return NextResponse.json(
      await scanPii({ fileUrl, filename, sessionId: typeof sessionId === "string" ? sessionId : undefined })
    );
  } catch (err) {
    return upstreamErrorResponse(err, "Personal data check unavailable");
  }
}

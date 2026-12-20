/**
 * app/api/pii-scan/route.ts — personal-data report for one dataset, used by the Join Datasets tab
 * (which never profiles a dataset, so it would otherwise never see one). Counts and percentages
 * only; see pii_redaction.scan_dataframe. Mirrors app/api/profile/route.ts.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { scanPii, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = await request.json().catch(() => null);

  if (!body || typeof body !== "object") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }

  const { fileUrl, filename } = body as Record<string, unknown>;

  if (typeof fileUrl !== "string" || typeof filename !== "string") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }

  try {
    return NextResponse.json(
      await scanPii(who, { fileUrl, filename })
    );
  } catch (err) {
    return upstreamErrorResponse(err, "Personal data check unavailable");
  }
}

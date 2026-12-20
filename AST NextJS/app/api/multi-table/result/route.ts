/**
 * app/api/multi-table/result/route.ts — a join result as a CSV or Excel download, or as a new dataset.
 * A dataset comes back as the same {url, filename} an upload gives, so every later step treats it as one.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { exportJoinResult, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const { resultId, kind } = body ?? {};
  if (typeof resultId !== "string" || (kind !== "csv" && kind !== "xlsx" && kind !== "dataset")) {
    return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    const res = await exportJoinResult(who, { resultId, kind });
    const headers = new Headers({ "Content-Type": res.headers.get("Content-Type") ?? "application/json" });
    const disposition = res.headers.get("Content-Disposition");
    if (disposition) headers.set("Content-Disposition", disposition);
    return new NextResponse(res.body, { headers });
  } catch (err) {
    return upstreamErrorResponse(err, "The result could not be exported");
  }
}

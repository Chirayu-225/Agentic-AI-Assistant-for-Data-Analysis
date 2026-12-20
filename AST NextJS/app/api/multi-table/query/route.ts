/**
 * app/api/multi-table/query/route.ts — answers a natural-language
 * question that requires joining 2+ already-uploaded datasets, via
 * DuckDB-backed SQL running inside the existing sandboxed pipeline.
 * See multi_table_service.py's docstring for the full safety design.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { runMultiTableQuery, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = await request.json().catch(() => null);

  if (!body || typeof body !== "object") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }

  const { datasets, query } = body as Record<string, unknown>;

  if (
    !Array.isArray(datasets) ||
    datasets.length < 2 ||
    typeof query !== "string"
  ) {
    return NextResponse.json(
      { error: INCOMPLETE_REQUEST },
      { status: 400 }
    );
  }

  try {
    const result = await runMultiTableQuery(who, {
      datasets: datasets as { alias: string; fileUrl: string; filename: string }[],
      query,
    });
    return NextResponse.json(result);
  } catch (err) {
    return upstreamErrorResponse(err, "Multi-table query service unavailable");
  }
}

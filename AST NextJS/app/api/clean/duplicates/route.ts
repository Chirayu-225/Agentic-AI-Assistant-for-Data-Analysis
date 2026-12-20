/**
 * app/api/clean/duplicates/route.ts — the user's answer to "keep or remove the identical rows": drops the repeats
 * (the first copy of each stays) from the table the questions use. Explicit click only.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { removeDuplicates, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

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
    return NextResponse.json(await removeDuplicates(who, { fileUrl, filename }));
  } catch (err) {
    return upstreamErrorResponse(err, "Duplicate removal unavailable");
  }
}

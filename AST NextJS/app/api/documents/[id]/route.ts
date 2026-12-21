/**
 * app/api/documents/[id]/route.ts — one of the user's documents, with its kept personal-data report and tables.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { getDocument, upstreamErrorResponse } from "@/lib/pythonClient";

export async function GET(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await getDocument(who, (await params).id));
  } catch (err) {
    return upstreamErrorResponse(err, "This document could not be opened");
  }
}

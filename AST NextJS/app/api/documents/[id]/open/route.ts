/**
 * app/api/documents/[id]/open/route.ts — opens a document that is indexed already. Its index is used as it is: nothing is
 * indexed or scanned again. Answers with what indexing answers with, so the Documents tab treats it the same way.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { openDocument, upstreamErrorResponse } from "@/lib/pythonClient";

export async function POST(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await openDocument(who, (await params).id));
  } catch (err) {
    return upstreamErrorResponse(err, "This document could not be opened");
  }
}

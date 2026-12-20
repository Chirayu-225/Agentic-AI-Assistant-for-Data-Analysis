/**
 * app/api/rag/index/status/route.ts — how an indexing job is going. The page asks about once a second.
 *
 * When the job has finished and real tables were found inside a PDF (see table_extraction.py), each comes back as base64
 * CSV bytes. This route stores each one through the same upload path as a browser file (uploadToPython -> local://<id>),
 * so an extracted table becomes an ordinary file the spreadsheet pipeline can use unchanged.
 */

import { NextRequest, NextResponse } from "next/server";
import type { SignedIn } from "@/lib/auth/backend";
import { requireUser } from "@/lib/auth/session";
import { indexStatus, uploadToPython, upstreamErrorResponse, INCOMPLETE_REQUEST, type ExtractedTable } from "@/lib/pythonClient";

async function storeTable(who: SignedIn, table: ExtractedTable): Promise<ExtractedTable> {
  if (!table.csv_base64) return table;
  try {
    const { url } = await uploadToPython(who, new Uint8Array(Buffer.from(table.csv_base64, "base64")), `${table.title}.csv`, {
      source: "document_table",
    });
    return { ...table, url, csv_base64: undefined }; // the browser needs the address, not the bytes as well
  } catch (err) {
    // One table that cannot be stored must not cost the user the others, or the document itself.
    console.error("Failed to store extracted table:", err);
    return table;
  }
}

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const { jobId } = body ?? {};
  if (typeof jobId !== "string") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    const job = await indexStatus(who, { jobId });
    if (job.result?.success && job.result.tables?.length) {
      job.result.tables = await Promise.all(job.result.tables.map((t) => storeTable(who, t)));
    }
    return NextResponse.json(job);
  } catch (err) {
    return upstreamErrorResponse(err, "Indexing service unavailable");
  }
}

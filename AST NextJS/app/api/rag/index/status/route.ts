/**
 * app/api/rag/index/status/route.ts — how an indexing job is going. The page asks about once a second.
 *
 * When the job has finished and real tables were found inside a PDF (see table_extraction.py), each comes back as base64
 * CSV bytes. This route stores each one through the same upload path as a browser file (uploadToPython -> local://<id>),
 * so an extracted table becomes an ordinary file the spreadsheet pipeline can use unchanged.
 */

import { NextRequest, NextResponse } from "next/server";
import { indexStatus, uploadToPython, upstreamErrorResponse, INCOMPLETE_REQUEST, type ExtractedTable } from "@/lib/pythonClient";

async function storeTable(table: ExtractedTable): Promise<ExtractedTable> {
  if (!table.csv_base64) return table;
  try {
    const { url } = await uploadToPython(new Uint8Array(Buffer.from(table.csv_base64, "base64")), `${table.title}.csv`);
    return { ...table, url, csv_base64: undefined }; // the browser needs the address, not the bytes as well
  } catch (err) {
    // One table that cannot be stored must not cost the user the others, or the document itself.
    console.error("Failed to store extracted table:", err);
    return table;
  }
}

export async function POST(request: NextRequest) {
  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const { jobId, sessionId } = body ?? {};
  if (typeof jobId !== "string" || typeof sessionId !== "string") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    const job = await indexStatus({ jobId, sessionId });
    if (job.result?.success && job.result.tables?.length) {
      job.result.tables = await Promise.all(job.result.tables.map(storeTable));
    }
    return NextResponse.json(job);
  } catch (err) {
    return upstreamErrorResponse(err, "Indexing service unavailable");
  }
}

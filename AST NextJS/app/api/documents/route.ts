/**
 * app/api/documents/route.ts — the signed-in user's indexed documents, the newest first. ?search= looks in their names.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { listDocuments, upstreamErrorResponse } from "@/lib/pythonClient";

export async function GET(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await listDocuments(who, (request.nextUrl.searchParams.get("search") ?? "").slice(0, 200)));
  } catch (err) {
    return upstreamErrorResponse(err, "Your documents could not be listed");
  }
}

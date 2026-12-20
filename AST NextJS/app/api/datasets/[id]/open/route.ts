/**
 * app/api/datasets/[id]/open/route.ts — opens a dataset that is there already, on its current version. Answers with the same
 * address and name an upload gives, so every later step treats it as one.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { openDataset, upstreamErrorResponse } from "@/lib/pythonClient";

export async function POST(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await openDataset(who, (await params).id));
  } catch (err) {
    return upstreamErrorResponse(err, "This dataset could not be opened");
  }
}

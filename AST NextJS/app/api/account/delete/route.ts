/**
 * app/api/account/delete/route.ts — GET counts what "Delete my data" removes, POST { confirm: "DELETE" } removes it.
 */
import { NextResponse, type NextRequest } from "next/server";
import { signedOutResponse } from "@/lib/auth/cookie";
import { requireUser } from "@/lib/auth/session";
import { deleteAccount, getAccountDeletion, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";

export async function GET() {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await getAccountDeletion(who));
  } catch (err) {
    return upstreamErrorResponse(err, "Your data could not be counted");
  }
}

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as { confirm?: unknown } | null;
  const confirm = body?.confirm;
  if (typeof confirm !== "string" || confirm.length > 20) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    const gone = await deleteAccount(who, confirm);
    if (!gone.success) return NextResponse.json(gone);
    return signedOutResponse(gone.finished ? "account-deleted" : "account-deleted-soon");
  } catch (err) {
    return upstreamErrorResponse(err, "Your account could not be deleted completely yet");
  }
}

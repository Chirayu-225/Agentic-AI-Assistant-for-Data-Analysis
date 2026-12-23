/**
 * app/api/account/delete/route.ts — GET counts what "Delete my data" removes, POST { confirm: "DELETE", teams } removes it. `teams` says for each team of
 * the counts who takes it over, or that it goes too.
 */
import { NextResponse, type NextRequest } from "next/server";
import { signedOutResponse } from "@/lib/auth/cookie";
import { requireUser } from "@/lib/auth/session";
import type { TeamChoices } from "@/lib/deletion";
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

  const body = (await request.json().catch(() => null)) as { confirm?: unknown; teams?: unknown } | null;
  const confirm = body?.confirm;
  const teams = Object.entries(body?.teams && typeof body.teams === "object" ? body.teams : {});
  const readable = teams.length <= 200 && teams.every(([id, choice]) => id.length <= 64 && typeof choice === "string" && choice.length <= 64);
  if (typeof confirm !== "string" || confirm.length > 20 || !readable) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    const gone = await deleteAccount(who, confirm, Object.fromEntries(teams) as TeamChoices);
    if (!gone.success) return NextResponse.json(gone);
    return signedOutResponse(gone.finished ? "account-deleted" : "account-deleted-soon");
  } catch (err) {
    return upstreamErrorResponse(err, "Your account could not be deleted completely yet");
  }
}

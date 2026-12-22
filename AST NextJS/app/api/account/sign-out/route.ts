/**
 * app/api/account/sign-out/route.ts — ends this session, or with { everywhere: true } all of the user's sessions.
 *
 * The session is ended in the backend, so a copied cookie stops working too. Signing out of this browser always works, even
 * when saved data cannot be reached; "everywhere" then says that it did not.
 */
import { NextResponse, type NextRequest } from "next/server";
import { callBackendAs } from "@/lib/auth/backend";
import { signedOutResponse as done } from "@/lib/auth/cookie";
import { DATABASE_DOWN } from "@/lib/auth/messages";
import { requireUser } from "@/lib/auth/session";

export async function POST(request: NextRequest) {
  const body = (await request.json().catch(() => null)) as { everywhere?: unknown } | null;
  const everywhere = body?.everywhere === true;

  const who = await requireUser();
  if (who instanceof NextResponse) {
    if (who.status === 401) return done("signed-out"); // it had ended already
    return everywhere ? who : done("signed-out-here");
  }
  const ended = await callBackendAs(who.user, who.settings, "/auth/sign-out", { everywhere }).then(
    (r) => r.ok,
    () => false,
  );
  if (!everywhere) return done(ended ? "signed-out" : "signed-out-here");
  if (!ended) return NextResponse.json({ success: false, error: DATABASE_DOWN }, { status: 503 });
  return done("signed-out-everywhere");
}

/** app/api/privacy/outside/route.ts — what AI programs outside of this app may get from the open workspace. The database decides who may change it. */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { OUTSIDE_CHOICES } from "@/lib/outside";
import { changeOutside, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const outside = OUTSIDE_CHOICES.find((c) => c.value === body?.outside)?.value;
  if (!outside) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await changeOutside(who, outside));
  } catch (err) {
    return upstreamErrorResponse(err, "This setting could not be changed");
  }
}

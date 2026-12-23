/**
 * app/api/privacy/route.ts — what the open workspace allows to be sent to the AI. GET reads it, POST changes it. Whether the
 * signed-in person may change it is decided by the database.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { BACKUP_CHOICES, HIGH_RISK_CHOICES, LEVELS } from "@/lib/privacy";
import { changePrivacy, getPrivacy, INCOMPLETE_REQUEST, upstreamErrorResponse } from "@/lib/pythonClient";

export async function GET() {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await getPrivacy(who));
  } catch (err) {
    return upstreamErrorResponse(err, "The privacy settings could not be loaded");
  }
}

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const level = LEVELS.find((l) => l.value === body?.level)?.value;
  const backup = BACKUP_CHOICES.find((c) => c.value === body?.backup)?.value;
  const highRisk = HIGH_RISK_CHOICES.find((c) => c.value === body?.highRisk)?.value;
  const viewersDownload = body?.viewersDownload;
  if (!level || !backup || !highRisk || typeof viewersDownload !== "boolean") {
    return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  try {
    return NextResponse.json(await changePrivacy(who, { level, backup, highRisk, viewersDownload }));
  } catch (err) {
    return upstreamErrorResponse(err, "The privacy settings could not be changed");
  }
}

/**
 * app/api/privacy/[step]/route.ts — about one dataset or document: what goes to the AI (preview), a column that is private or not
 * (column), or this person's yes to a file with a lot of personal data (allow).
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { PRIVACY_STEPS } from "@/lib/privacy";
import { INCOMPLETE_REQUEST, privacyStep, upstreamErrorResponse } from "@/lib/pythonClient";

const text = (value: unknown, most: number) => (typeof value === "string" && value.length > 0 && value.length <= most ? value : null);

export async function POST(request: NextRequest, { params }: { params: Promise<{ step: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const asked = (await params).step;
  const step = PRIVACY_STEPS.find((s) => s === asked);
  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  const docId = text(body?.docId, 64);
  const fileUrl = text(body?.fileUrl, 2000);
  const filename = text(body?.filename, 1000);
  const column = text(body?.column, 500);
  const incomplete = step === "column" ? !fileUrl || !filename || !column || typeof body?.private !== "boolean" : !docId && (!fileUrl || !filename);
  if (!step || incomplete) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    const item = docId ? { docId } : { fileUrl: fileUrl ?? "", filename: filename ?? "" };
    return NextResponse.json(await privacyStep(who, step, step === "column" ? { ...item, column, private: body?.private } : { ...item, join: body?.join === true }));
  } catch (err) {
    return upstreamErrorResponse(err, step === "preview" ? "What goes to the AI could not be shown" : "This could not be changed");
  }
}

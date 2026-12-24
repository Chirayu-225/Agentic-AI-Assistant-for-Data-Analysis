/**
 * app/api/datasets/[id]/cleaning/route.ts — what waits for a decision about the cleaning of a dataset, and the decisions.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { MOST_ANSWERS, type CleaningAnswer } from "@/lib/cleaning";
import { decideCleaning, getCleaning, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

type Address = { params: Promise<{ id: string }> };

export async function GET(request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  try {
    return NextResponse.json(await getCleaning(who, (await params).id, request.nextUrl.searchParams.get("again") === "true"));
  } catch (err) {
    return upstreamErrorResponse(err, "The cleaning of this dataset could not be read");
  }
}

const isText = (v: unknown, most: number): v is string => typeof v === "string" && v.length > 0 && v.length <= most;

export async function POST(request: NextRequest, { params }: Address) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = (await request.json().catch(() => null)) as { answers?: unknown; agree?: unknown } | null;
  const given = Array.isArray(body?.answers) ? (body.answers as Record<string, unknown>[]) : null;
  if (!given || given.length > MOST_ANSWERS || !given.every((a) => a && isText(a.question, 200) && isText(a.choice, 300) && isText(a.seen, 64))) {
    return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  }
  const answers: CleaningAnswer[] = given.map((a) => ({ question: String(a.question), choice: String(a.choice), seen: String(a.seen) }));
  try {
    return NextResponse.json(await decideCleaning(who, (await params).id, answers, body?.agree === true));
  } catch (err) {
    return upstreamErrorResponse(err, "These choices could not be applied");
  }
}

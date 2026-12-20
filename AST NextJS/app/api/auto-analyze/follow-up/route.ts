/**
 * app/api/auto-analyze/follow-up/route.ts — answers a follow-up question
 * about the insights already shown from Auto-Analyze. See
 * auto_analyze_service.answer_followup's docstring for the two-step
 * decide-then-answer design this exists to trigger.
 */

import { NextRequest, NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { askFollowUp, upstreamErrorResponse, INCOMPLETE_REQUEST } from "@/lib/pythonClient";

export async function POST(request: NextRequest) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const body = await request.json().catch(() => null);

  if (!body || typeof body !== "object") {
    return NextResponse.json({ error: INCOMPLETE_REQUEST }, { status: 400 });
  }

  const { fileUrl, filename, insights, question, priorQa, reportId } = body as Record<string, unknown>;

  if (
    typeof fileUrl !== "string" ||
    typeof filename !== "string" ||
    typeof question !== "string" ||
    !Array.isArray(insights)
  ) {
    return NextResponse.json(
      { error: INCOMPLETE_REQUEST },
      { status: 400 }
    );
  }

  try {
    const result = await askFollowUp(who, {
      fileUrl,
      filename,
      insights: insights as { finding: string; action: string }[],
      question,
      priorQa: Array.isArray(priorQa) ? (priorQa as { question: string; answer: string }[]) : [],
      reportId: typeof reportId === "string" ? reportId : "",
    });
    return NextResponse.json(result);
  } catch (err) {
    return upstreamErrorResponse(err, "Follow-up service unavailable");
  }
}

/**
 * app/api/service/[part]/route.ts — one part of the administrator's page: service, people or jobs. POST to people changes a limit or pauses. Whether the signed-in person is an
 * administrator is decided by the backend and its database.
 */
import { NextResponse, type NextRequest } from "next/server";
import { requireUser } from "@/lib/auth/session";
import { changePerson, getServicePart, INCOMPLETE_REQUEST, listQuery, upstreamErrorResponse } from "@/lib/pythonClient";
import { SERVICE_PARTS, type ServiceChange } from "@/lib/service";

export async function GET(request: NextRequest, { params }: { params: Promise<{ part: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const asked = (await params).part;
  const part = SERVICE_PARTS.find((p) => p === asked);
  if (!part) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await getServicePart(who, part, part === "people" ? listQuery(request.nextUrl.searchParams) : ""));
  } catch (err) {
    return upstreamErrorResponse(err, "The figures could not be loaded");
  }
}

function readChange(body: unknown): ServiceChange | null {
  const { change, person, limit, paused } = (body ?? {}) as Record<string, unknown>;
  if (typeof person !== "string") return null;
  if (change === "limit" && (limit === null || (typeof limit === "number" && Number.isInteger(limit)))) return { change, person, limit };
  return change === "pause" && typeof paused === "boolean" ? { change, person, paused } : null;
}

export async function POST(request: NextRequest, { params }: { params: Promise<{ part: string }> }) {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;

  const change = (await params).part === "people" ? readChange(await request.json().catch(() => null)) : null;
  if (!change) return NextResponse.json({ success: false, error: INCOMPLETE_REQUEST }, { status: 400 });
  try {
    return NextResponse.json(await changePerson(who, change));
  } catch (err) {
    return upstreamErrorResponse(err, "This could not be changed");
  }
}

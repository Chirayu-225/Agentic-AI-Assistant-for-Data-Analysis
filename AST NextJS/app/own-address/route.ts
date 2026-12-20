/**
 * app/own-address/route.ts — sends a visitor from 127.0.0.1 to the app's own address. Middleware hands such requests over,
 * because a redirect made in middleware is shortened to a path by Next.js, which would lead back to 127.0.0.1 for ever.
 */
import { NextResponse, type NextRequest } from "next/server";
import { authSettings } from "@/lib/auth/config";
import { NOT_SET_UP } from "@/lib/auth/messages";

export const dynamic = "force-dynamic";

export function GET(request: NextRequest) {
  const settings = authSettings();
  if (!settings) return NextResponse.json({ success: false, error: NOT_SET_UP }, { status: 503 });
  const asked = request.headers.get("x-ast-path") ?? "/"; // always set by middleware
  return NextResponse.redirect(settings.appOrigin + (asked.startsWith("/own-address") ? "/" : asked));
}

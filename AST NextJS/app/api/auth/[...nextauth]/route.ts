/**
 * app/api/auth/[...nextauth]/route.ts — Auth.js: starts a sign-in with Google or GitHub, and receives the answer at
 * /api/auth/callback/google and /api/auth/callback/github. See lib/auth/options.ts.
 */
import NextAuth from "next-auth";
import { NextResponse, type NextRequest } from "next/server";
import { authSettings } from "@/lib/auth/config";
import { NOT_SET_UP } from "@/lib/auth/messages";
import { authOptions } from "@/lib/auth/options";

export const dynamic = "force-dynamic";

async function handler(request: NextRequest, context: { params: Promise<{ nextauth: string[] }> }) {
  const settings = authSettings();
  if (!settings) return NextResponse.json({ success: false, error: NOT_SET_UP }, { status: 503 });

  // "Cancel" at the provider comes back as an error. Auth.js would report it like any failure; here it gets its own words.
  const problem = request.nextUrl.searchParams.get("error");
  if (problem && request.nextUrl.pathname.startsWith("/api/auth/callback/")) {
    const message = problem === "access_denied" ? "cancelled" : "failed";
    return NextResponse.redirect(`${settings.appOrigin}/signin?message=${message}`);
  }
  return NextAuth(request, context, authOptions(settings));
}

export { handler as GET, handler as POST };

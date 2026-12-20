/**
 * app/api/health/route.ts — live status for the sidebar: is the Python
 * backend reachable, and which models is it configured with. Replaces
 * hard-coded "ONLINE / AES-256 / 99.97% uptime" values that nothing measured. For signed-in users, like every other route.
 */

import { NextResponse } from "next/server";
import { requireUser } from "@/lib/auth/session";

export const dynamic = "force-dynamic";

export async function GET() {
  const who = await requireUser();
  if (who instanceof NextResponse) return who;
  const base = process.env.PYTHON_SERVICE_URL?.replace(/\/+$/, "");
  if (!base) return NextResponse.json({ online: false, reason: "the analysis service address is not set up" });
  try {
    const res = await fetch(`${base}/health`, { cache: "no-store", signal: AbortSignal.timeout(4000) });
    if (!res.ok) return NextResponse.json({ online: false, reason: "the analysis service answered with an error" });
    const data = (await res.json()) as {
      models?: { code?: string; chat?: string };
      fallbackConfigured?: boolean;
      sandboxMemoryCap?: boolean;
    };
    return NextResponse.json({ online: true, models: data.models ?? null, fallbackConfigured: data.fallbackConfigured ?? false, sandboxMemoryCap: data.sandboxMemoryCap ?? null });
  } catch {
    return NextResponse.json({ online: false, reason: "the analysis service could not be reached" });
  }
}

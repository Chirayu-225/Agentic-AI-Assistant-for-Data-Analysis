/**
 * app/access/layout.tsx — with the gate off there is nothing to sign in to,
 * so /access sends the visitor to the main page.
 */

import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import { gateMode } from "@/lib/accessGate";

// Read ACCESS_CODE on each request, not once at build time.
export const dynamic = "force-dynamic";

export default function AccessLayout({ children }: { children: ReactNode }) {
  if (gateMode() === "off") redirect("/");
  return children;
}

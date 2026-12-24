"use client";

import { useEffect, useState } from "react";
import { WorkspaceLink } from "@/components/OpenWorkspace";
import { askBi } from "@/lib/askBi";

export const ALERTS_CHANGED = "ast-alerts-changed"; // the page that handled one says so

/** How many alerts are open, beside the account. Nothing when there are none, or when it cannot be read: the Monitor page says why. */
export default function AlertsBadge() {
  const [open, setOpen] = useState(0);
  useEffect(() => {
    let stale = false;
    const read = () =>
      askBi<{ open: number }>("alerts?state=count").then(
        (r) => !stale && setOpen(r.open),
        () => undefined,
      );
    void read();
    window.addEventListener(ALERTS_CHANGED, read);
    return () => {
      stale = true;
      window.removeEventListener(ALERTS_CHANGED, read);
    };
  }, []);
  if (open === 0) return null;
  return (
    <WorkspaceLink href="/monitor" className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-danger-border font-mono text-sm text-danger-soft hover:underline whitespace-nowrap">
      <span aria-hidden>●</span> {open} {open === 1 ? "alert" : "alerts"}
    </WorkspaceLink>
  );
}

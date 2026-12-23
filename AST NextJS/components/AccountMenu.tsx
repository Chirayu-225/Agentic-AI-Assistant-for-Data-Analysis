"use client";

import AlertsBadge from "@/components/AlertsBadge";
import { WorkspaceLink } from "@/components/OpenWorkspace";
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { signOut } from "@/lib/signOut";

const AccountContext = createContext<string | null>(null);

export function AccountProvider({ email, children }: { email: string; children: ReactNode }) {
  return <AccountContext.Provider value={email}>{children}</AccountContext.Provider>;
}

const PAGES = [
  { href: "/datasets", label: "My datasets" },
  { href: "/metrics", label: "Metrics" },
  { href: "/monitor", label: "Monitor" },
  { href: "/dashboards", label: "Dashboards" },
  { href: "/briefs", label: "Weekly brief" },
  { href: "/memory", label: "Memory" },
  { href: "/history", label: "History" },
  { href: "/team", label: "Team" },
  { href: "/privacy", label: "Privacy" },
  { href: "/account", label: "Account" },
];

/** The signed-in address, top right, with the menu under it. */
export default function AccountMenu() {
  const email = useContext(AccountContext);
  const [open, setOpen] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const outside = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    const escape = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  if (!email) return null;
  const item = "block w-full text-left px-4 py-2 font-mono text-sm text-text hover:text-accent hover:bg-accent/10";
  return (
    <div ref={box} className="relative flex items-center gap-3">
      <AlertsBadge />
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        className="inline-flex items-center gap-2 px-3 py-1.5 rounded-md border border-border bg-panel
                   font-mono text-sm text-muted hover:text-accent hover:border-accent/60 transition-colors"
      >
        <span className="truncate max-w-[16rem]">{email}</span>
        <span aria-hidden>{open ? "▴" : "▾"}</span>
      </button>
      {open && (
        <div role="menu" className="absolute right-0 top-full mt-2 w-52 border border-border rounded-md bg-panel py-1 z-20 shadow-lg">
          {PAGES.map((p) => (
            <WorkspaceLink key={p.href} role="menuitem" href={p.href} onClick={() => setOpen(false)} className={item}>
              {p.label}
            </WorkspaceLink>
          ))}
          <button
            type="button"
            role="menuitem"
            onClick={async () => setProblem(await signOut(false))}
            className={`${item} border-t border-border`}
          >
            Sign out
          </button>
          {problem && <p className="px-4 py-2 text-danger text-sm">{problem}</p>}
        </div>
      )}
    </div>
  );
}

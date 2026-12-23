"use client";

import type { ButtonHTMLAttributes, ReactNode } from "react";

/** Small parts that the pages about metrics, monitoring and briefs share. */
export const FIELD = "rounded-md border border-border bg-canvas px-3 py-2 font-mono text-base text-text focus:outline-none focus:border-accent";

export function Button({ danger, className = "", ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { danger?: boolean }) {
  return (
    <button
      type="button"
      {...rest}
      className={`px-4 py-2 rounded-md border border-border bg-canvas font-mono text-sm hover:bg-border transition-colors disabled:opacity-50 ${danger ? "text-danger-soft" : "text-accent"} ${className}`}
    />
  );
}

export function Labelled({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-1.5">
      <span className="font-mono text-[13px] text-muted tracking-widest">{label}</span>
      {children}
    </label>
  );
}

export function Problem({ children }: { children: ReactNode }) {
  if (!children) return null;
  return (
    <p role="alert" className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 text-danger-soft text-base break-words">
      {children}
    </p>
  );
}

export function Section({ title, children, aside }: { title: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-mono text-[13px] text-muted tracking-widest">{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

export const Waiting = ({ children }: { children: ReactNode }) => <p className="font-mono text-base text-accent animate-pulse">▸ {children}</p>;
export const Note = ({ children }: { children: ReactNode }) => <p className="border border-border rounded-lg bg-panel p-6 text-text text-base">{children}</p>;

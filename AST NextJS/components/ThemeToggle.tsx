"use client";

import { useTheme } from "@/lib/theme";

/** Single button that flips between dark and light mode; the choice is saved. */
export default function ThemeToggle() {
  const { theme, toggle } = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={`Switch to ${next} mode`}
      title={`Switch to ${next} mode`}
      className="inline-flex items-center gap-2 px-3 py-1.5 rounded-md border border-border bg-panel
                 font-mono text-sm text-muted hover:text-accent hover:border-accent/60 transition-colors"
    >
      {theme === "dark" ? (
        // sun: shown in dark mode, click for light
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
        </svg>
      ) : (
        // moon: shown in light mode, click for dark
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
        </svg>
      )}
      {theme === "dark" ? "LIGHT MODE" : "DARK MODE"}
    </button>
  );
}

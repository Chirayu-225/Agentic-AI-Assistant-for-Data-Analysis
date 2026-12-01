"use client";

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

export type Theme = "dark" | "light";
export const THEME_STORAGE_KEY = "aa-theme";

/**
 * Runs inline in <head> before React hydrates (see app/layout.tsx), so the
 * saved theme is applied before first paint and there is no dark->light flash.
 * Kept as a plain string because it must not depend on any bundle.
 */
export const themeInitScript = `(function(){try{var t=localStorage.getItem("${THEME_STORAGE_KEY}");if(t!=="light"&&t!=="dark")t="dark";var c=document.documentElement.classList;c.remove("light","dark");c.add(t);}catch(e){document.documentElement.classList.add("dark");}})();`;

const ThemeContext = createContext<{ theme: Theme; toggle: () => void; setTheme: (t: Theme) => void }>({
  theme: "dark",
  toggle: () => {},
  setTheme: () => {},
});

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<Theme>("dark");

  // Pick up whatever the init script already applied.
  useEffect(() => {
    setThemeState(document.documentElement.classList.contains("light") ? "light" : "dark");
  }, []);

  const setTheme = useCallback((t: Theme) => {
    const c = document.documentElement.classList;
    c.remove("light", "dark");
    c.add(t);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, t);
    } catch {
      /* storage can be unavailable (private mode); the toggle still works for this visit */
    }
    setThemeState(t);
  }, []);

  const toggle = useCallback(() => setTheme(theme === "dark" ? "light" : "dark"), [theme, setTheme]);

  return <ThemeContext.Provider value={{ theme, toggle, setTheme }}>{children}</ThemeContext.Provider>;
}

export const useTheme = () => useContext(ThemeContext);

/**
 * Plotly takes literal colors, not CSS classes, so charts get their palette
 * from here. Values mirror the tokens in app/globals.css.
 */
const CHART_THEMES = {
  dark: {
    paper: "#11151F",
    plot: "#161B27",
    font: "#DDE1E8",
    grid: "#242B3D",
    colors: ["#2DD4BF", "#818CF8", "#F472B6", "#FBBF24", "#34D399", "#60A5FA"],
  },
  light: {
    paper: "#FFFFFF",
    plot: "#F8FAFC",
    font: "#1A1F2B",
    grid: "#D9DEE7",
    colors: ["#0D9488", "#4F46E5", "#DB2777", "#D97706", "#059669", "#2563EB"],
  },
} as const;

export type ChartTheme = (typeof CHART_THEMES)[Theme];

export function useChartTheme(): ChartTheme {
  return CHART_THEMES[useTheme().theme];
}

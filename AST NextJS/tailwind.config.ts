import type { Config } from "tailwindcss";

// Colors originally lifted from the Streamlit app's .streamlit/config.toml.
// Each token now reads a CSS variable defined per theme in app/globals.css,
// so every existing class (bg-panel, text-muted, border-accent/40...) follows
// the light/dark toggle with no per-component changes.
const v = (name: string) => `rgb(var(--c-${name}) / <alpha-value>)`;

const config: Config = {
  darkMode: "class",
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        canvas: v("canvas"),
        panel: v("panel"),
        "panel-2": v("panel-2"),
        border: v("border"),
        accent: v("accent"),
        text: v("text"),
        muted: v("muted"),
        finding: v("finding"),
        action: v("action"),
        danger: {
          DEFAULT: v("danger"),
          soft: v("danger-soft"),
          bg: v("danger-bg"),
          border: v("danger-border"),
          edge: v("danger-edge"),
        },
        warn: {
          DEFAULT: v("warn"),
          soft: v("warn-soft"),
          pale: v("warn-pale"),
          bg: v("warn-bg"),
          border: v("warn-border"),
        },
        success: v("success"),
      },
      fontFamily: {
        mono: ["JetBrains Mono", "monospace"],
        sans: ["Inter", "sans-serif"],
      },
    },
  },
  plugins: [],
};

export default config;

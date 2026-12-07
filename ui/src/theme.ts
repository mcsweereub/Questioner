// The shared hub theme, as Covr reads it. A ThemePackage is defined by the hub's theme package
// (TheInformantGUI ui/src/theme, moving to hub-kit); this is the same shape, so the hub can hand
// every app the same object. Covr maps its --cvr-* tokens from the --hub-* properties
// (styles.css), so a hub that sets --hub-* on a wrapper works too.
import type { CSSProperties } from "react";

export interface ThemePackage {
  id: string;
  name: string;
  mode: "light" | "dark";
  colors: {
    bg: string;
    surface: string;
    fg: string;
    muted: string;
    line: string;
    accent: string;
    positive: string;
    warning: string;
    danger: string;
  };
  palette: string[];
  fonts: { ui: string; reading: string; heading: string };
  radius: number;
  density: "comfortable" | "compact";
}

const FONTS: Record<string, string> = {
  inter: '"Inter Variable", "Segoe UI", system-ui, sans-serif',
  "source-serif": '"Source Serif 4 Variable", Georgia, "Times New Roman", serif',
  segoe: '"Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif',
  georgia: 'Georgia, "Times New Roman", serif',
  system: "system-ui, sans-serif",
};

const isColor = (v: unknown): v is string => typeof v === "string" && /^#[0-9a-fA-F]{3,8}$/.test(v);

/** The package as --hub-* properties. Values that aren't plain hex colours / known fonts are skipped
 *  (the package comes from outside this app, so nothing reaches CSS unchecked). */
export function hubVars(t: ThemePackage): CSSProperties {
  const vars: Record<string, string> = {};
  for (const [k, v] of Object.entries(t.colors ?? {})) if (isColor(v)) vars[`--hub-${k}`] = v;
  (t.palette ?? []).slice(0, 8).forEach((p, i) => {
    if (isColor(p)) vars[`--hub-p${i}`] = p;
  });
  for (const k of ["ui", "reading", "heading"] as const) {
    const stack = FONTS[t.fonts?.[k]];
    if (stack) vars[`--hub-font-${k}`] = stack;
  }
  if (Number.isFinite(t.radius) && t.radius >= 0 && t.radius <= 24) vars["--hub-radius"] = `${t.radius}px`;
  vars["--hub-space"] = t.density === "compact" ? "0.78" : "1";
  vars["color-scheme"] = t.mode === "dark" ? "dark" : "light";
  return vars as CSSProperties;
}

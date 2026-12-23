/** lib/bridgePlace.ts — server only: where the bridge for outside AI programs is on this computer. */
import { existsSync } from "node:fs";
import path from "node:path";
import type { Bridge } from "@/lib/outsideSettings";

export function bridgePlace(): Bridge {
  const folder = path.resolve(/* turbopackIgnore: true */ process.cwd(), "..", "AST outside");
  const python = path.join(folder, "venv", "Scripts", "python.exe");
  let port = 8000;
  try {
    port = Number(new URL(process.env.PYTHON_SERVICE_URL ?? "").port) || 8000;
  } catch {
    // not set: the usual port
  }
  return { python, script: path.join(folder, "bridge.py"), installed: existsSync(python), port };
}

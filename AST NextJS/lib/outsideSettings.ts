/**
 * lib/outsideSettings.ts — the ready-made texts that connect an AI program with this app over the bridge in "AST outside/".
 * They hold the access token, so they are made on the page and never sent anywhere.
 */

/** Where the bridge is on this computer, from GET /api/outside-tokens. */
export interface Bridge {
  python: string;
  script: string;
  installed: boolean; // its own Python environment is there
  port: number; // where the app answers
}

export const SERVER_NAME = "ai-data-assistant";

function environment(token: string, bridge: Bridge, webPort: string): Record<string, string> {
  return {
    AST_OUTSIDE_TOKEN: token,
    ...(bridge.port !== 8000 ? { AST_PORT: String(bridge.port) } : {}),
    ...(webPort && webPort !== "3000" ? { AST_WEB_PORT: webPort } : {}),
  };
}

/** For Claude Desktop, Cursor and other programs with a settings file. */
export function settingsText(token: string, bridge: Bridge, webPort = ""): string {
  return JSON.stringify({ mcpServers: { [SERVER_NAME]: { command: bridge.python, args: [bridge.script], env: environment(token, bridge, webPort) } } }, null, 2);
}

/** A text between single quotes in PowerShell. */
const quoted = (s: string) => `'${s.replace(/['‘’‚‛]/g, "$&$&")}'`;

/** For Claude Code, in PowerShell. '--' is quoted, because PowerShell can take a bare one for itself. */
export function addCommand(token: string, bridge: Bridge, webPort = ""): string {
  const env = Object.entries(environment(token, bridge, webPort)).map(([k, v]) => `--env ${k}=${v}`);
  return `claude mcp add --scope user ${env.join(" ")} --transport stdio ${SERVER_NAME} '--' ${quoted(bridge.python)} ${quoted(bridge.script)}`;
}

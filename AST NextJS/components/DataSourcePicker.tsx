"use client";

import { useState } from "react";
import FileUpload, { UploadedFile } from "@/components/FileUpload";
import { getOrCreateSessionId } from "@/lib/sessionId";
import type { ConnectorImportResponse } from "@/lib/pythonClient";

type Source = "upload" | "drive" | "postgres" | "mysql";
type Engine = "postgres" | "mysql";

export interface ImportedDataset extends UploadedFile {
  note?: string;
}

const TABS: { id: Source; label: string }[] = [
  { id: "upload", label: "Upload file" },
  { id: "drive", label: "Google Drive" },
  { id: "postgres", label: "PostgreSQL" },
  { id: "mysql", label: "MySQL" },
];

/** What differs between the two database engines; the form itself is shared. */
const ENGINES: Record<Engine, {
  name: string; route: string; defaultPort: string; hostHint: string; tableHint: string; tableLabel: string;
}> = {
  postgres: {
    name: "PostgreSQL", route: "/api/connect/postgres", defaultPort: "5432",
    hostHint: "localhost or db.example.com", tableHint: "orders or sales.orders", tableLabel: "TABLE (OR SCHEMA.TABLE)",
  },
  mysql: {
    name: "MySQL", route: "/api/connect/mysql", defaultPort: "3306",
    hostHint: "localhost or db.example.com", tableHint: "orders", tableLabel: "TABLE NAME",
  },
};

const inputCls =
  "w-full bg-base border border-border rounded-md px-3 py-2 font-mono text-xs text-text placeholder:text-muted focus:outline-none focus:border-accent disabled:opacity-50";
const labelCls = "font-mono text-[10px] text-muted tracking-widest mb-1 block";
const buttonCls =
  "px-4 py-2 rounded-md bg-accent text-base font-mono text-xs font-semibold disabled:opacity-40";

/** Where a dataset comes from: a local file, a Google Drive link, or a PostgreSQL / MySQL table.
 * Whatever the source, the backend stores it and hands back the same {url, filename} an upload
 * gives, so the caller treats all of them the same.
 *
 * `singleDataset` is for the Spreadsheet Analysis sidebar, which analyses one dataset at a time:
 * a Drive folder (or several links) still imports, but only the first file is handed on, with a
 * note pointing to the Join Datasets tab. `compact` stacks the form for the narrow sidebar. */
export default function DataSourcePicker({
  onImported,
  onImportedMany,
  datasetNumber,
  title,
  compact = false,
  singleDataset = false,
}: {
  onImported: (file: ImportedDataset) => void;
  /** Called instead of onImported when one import brings back several files (a Drive folder, or several links). */
  onImportedMany?: (files: ImportedDataset[], note?: string) => void;
  datasetNumber?: number;
  title?: string;
  compact?: boolean;
  singleDataset?: boolean;
}) {
  const [source, setSource] = useState<Source>("upload");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [driveLink, setDriveLink] = useState("");

  function done(file: ImportedDataset) {
    if (singleDataset) setNotice(`Loaded ${file.filename}${file.note ? ` — ${file.note}` : ""}`);
    onImported(file);
  }

  async function post(path: string, body: Record<string, unknown>) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body, sessionId: getOrCreateSessionId() }),
      });
      const data = (await res.json().catch(() => ({}))) as ConnectorImportResponse & { error?: string };
      if (!res.ok || !data.success || !data.url || !data.filename) {
        setError(data.error ?? "Import failed. Please try again.");
        return false;
      }
      if (data.files && data.files.length > 0) {
        const files = data.files.map((f) => ({ url: f.url, filename: f.filename }));
        if (singleDataset) {
          const extra = files.length > 1
            ? `${files.length} files were found; this tab analyses one at a time, so only the first was loaded. ` +
              "Use the Join Datasets tab to work with all of them."
            : data.note;
          done({ ...files[0], note: extra });
        } else if (onImportedMany) onImportedMany(files, data.note);
        else files.forEach((f, i) => onImported({ ...f, note: i === 0 ? data.note : undefined }));
        return true;
      }
      done({ url: data.url, filename: data.filename, note: data.note });
      return true;
    } catch {
      setError("Could not reach the server. Please try again.");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function importDrive() {
    if (await post("/api/connect/google-drive", { link: driveLink })) setDriveLink("");
  }

  const heading = title ?? (datasetNumber !== undefined ? `// ADD DATASET ${datasetNumber}` : "// DATA INGEST");

  return (
    <div className={compact ? "" : "border border-border rounded-md p-3"}>
      <p className="font-mono text-[11px] text-muted tracking-widest mb-2">{heading}</p>
      <div className={`flex gap-1 mb-3 ${compact ? "flex-wrap" : ""}`} role="tablist">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={source === t.id}
            onClick={() => { setSource(t.id); setError(null); setNotice(null); }}
            disabled={busy}
            className={`font-mono rounded-md border ${compact ? "text-[11px] px-2 py-1" : "text-xs px-3 py-1.5"} ${
              source === t.id ? "border-accent text-accent" : "border-border text-muted hover:text-text"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {source === "upload" && (
        <FileUpload
          compact
          onUploaded={(f) => done(f)}
          accept=".csv,.xlsx,.xls"
          label="// FROM YOUR COMPUTER"
          helperText={compact ? "200MB per file • CSV, XLSX, XLS" : "CSV, XLSX, XLS"}
        />
      )}

      {source === "drive" && (
        <div className="flex flex-col gap-2">
          <label className={labelCls} htmlFor="drive-link">
            {singleDataset ? "GOOGLE DRIVE FILE OR GOOGLE SHEETS LINK" : "GOOGLE DRIVE FOLDER, OR FILE / GOOGLE SHEETS LINKS"}
          </label>
          <textarea
            id="drive-link"
            value={driveLink}
            onChange={(e) => setDriveLink(e.target.value)}
            onKeyDown={(e) => (e.ctrlKey || e.metaKey) && e.key === "Enter" && driveLink.trim() && !busy && importDrive()}
            disabled={busy}
            rows={singleDataset ? 2 : 3}
            placeholder={singleDataset
              ? "https://docs.google.com/spreadsheets/d/…"
              : "https://drive.google.com/drive/folders/…   (a whole folder)\nhttps://drive.google.com/file/d/…/view   (or one link per line)"}
            className={`${inputCls} resize-y`}
          />
          {singleDataset ? (
            <p className="font-mono text-[11px] text-muted">
              Paste the link to a CSV, Excel file or Google Sheet shared as{" "}
              <span className="text-text">&quot;Anyone with the link&quot; (Viewer)</span>. The app does not sign in to
              your Google account. A Google Sheet imports its first tab, or the tab in the link (…#gid=).
            </p>
          ) : (
            <p className="font-mono text-[11px] text-muted">
              Paste a <span className="text-text">folder</span> link to import every CSV, Excel file and Google Sheet in it
              (up to 12; subfolders are not opened), or paste several file links, one per line. Share the folder or files as{" "}
              <span className="text-text">&quot;Anyone with the link&quot; (Viewer)</span> first — the app does not
              sign in to your Google account, so private files can&apos;t be read. A Google Sheet imports its
              first tab, or the tab in the link (…#gid=). Ctrl+Enter imports.
            </p>
          )}
          <div>
            <button onClick={importDrive} disabled={busy || !driveLink.trim()} className={buttonCls}>
              {busy ? "Importing…" : "Import from Drive"}
            </button>
          </div>
        </div>
      )}

      {(source === "postgres" || source === "mysql") && (
        <DatabaseForm key={source} engine={source} busy={busy} compact={compact} post={post} />
      )}

      {notice && <p className="font-mono text-[11px] text-accent mt-3">✓ {notice}</p>}
      {error && <p className="font-mono text-xs text-red-400 mt-3">⚠ {error}</p>}
    </div>
  );
}

/** One form for both engines. Keyed by engine in the parent, so switching tabs starts clean and a
 * password typed for one engine is never sent to the other. */
function DatabaseForm({
  engine, busy, compact, post,
}: {
  engine: Engine;
  busy: boolean;
  compact: boolean;
  post: (path: string, body: Record<string, unknown>) => Promise<boolean>;
}) {
  const cfg = ENGINES[engine];
  const [host, setHost] = useState("");
  const [port, setPort] = useState(cfg.defaultPort);
  const [database, setDatabase] = useState("");
  const [table, setTable] = useState("");
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [ssl, setSsl] = useState(false);
  const [limit, setLimit] = useState("");

  const ready = host.trim() && database.trim() && table.trim() && user;
  const id = (f: string) => `${engine}-${f}`;
  const pair = compact ? "flex flex-col gap-3" : "grid grid-cols-2 gap-3";

  async function submit() {
    const ok = await post(cfg.route, {
      host: host.trim(), port, database: database.trim(), table: table.trim(), user, password, ssl,
      limit: limit.trim(),
    });
    if (ok) {
      setPassword(""); // never keep the password around once it has been used
      setTable("");
    }
  }

  return (
    <form
      className="flex flex-col gap-3"
      autoComplete="off"
      onSubmit={(e) => { e.preventDefault(); if (ready && !busy) submit(); }}
    >
      <div className={compact ? "grid grid-cols-3 gap-2" : "grid grid-cols-3 gap-3"}>
        <div className="col-span-2">
          <label className={labelCls} htmlFor={id("host")}>HOST</label>
          <input id={id("host")} value={host} onChange={(e) => setHost(e.target.value)} disabled={busy}
            placeholder={compact ? "localhost" : cfg.hostHint} className={inputCls} />
        </div>
        <div>
          <label className={labelCls} htmlFor={id("port")}>PORT</label>
          <input id={id("port")} value={port} onChange={(e) => setPort(e.target.value)} disabled={busy}
            inputMode="numeric" className={inputCls} />
        </div>
      </div>
      <div className={pair}>
        <div>
          <label className={labelCls} htmlFor={id("db")}>DATABASE</label>
          <input id={id("db")} value={database} onChange={(e) => setDatabase(e.target.value)} disabled={busy}
            placeholder="shop" className={inputCls} />
        </div>
        <div>
          <label className={labelCls} htmlFor={id("table")}>{cfg.tableLabel}</label>
          <input id={id("table")} value={table} onChange={(e) => setTable(e.target.value)} disabled={busy}
            placeholder={cfg.tableHint} className={inputCls} />
        </div>
      </div>
      <div className={pair}>
        <div>
          <label className={labelCls} htmlFor={id("user")}>USERNAME</label>
          <input id={id("user")} value={user} onChange={(e) => setUser(e.target.value)} disabled={busy}
            autoComplete="off" className={inputCls} />
        </div>
        <div>
          <label className={labelCls} htmlFor={id("pass")}>PASSWORD</label>
          <input id={id("pass")} type="password" value={password} onChange={(e) => setPassword(e.target.value)}
            disabled={busy} autoComplete="new-password" className={inputCls} />
        </div>
      </div>
      <div className="flex items-center gap-4 flex-wrap">
        <label className="font-mono text-xs text-text flex items-center gap-2">
          <input type="checkbox" checked={ssl} onChange={(e) => setSsl(e.target.checked)} disabled={busy} />
          Use SSL
        </label>
        <label className="font-mono text-xs text-muted flex items-center gap-2 whitespace-nowrap">
          Max rows
          <input value={limit} onChange={(e) => setLimit(e.target.value)} disabled={busy} inputMode="numeric"
            placeholder="200000" className={`${inputCls} ${compact ? "w-24" : "w-28"}`} />
        </label>
      </div>
      <p className="font-mono text-[11px] text-muted">
        Reads one whole table{engine === "postgres" ? " or view" : ""}, read-only. Your password is used for this
        import only and is never saved or logged. Use an account that can only read this database.
      </p>
      <div>
        <button type="submit" disabled={busy || !ready} className={buttonCls}>
          {busy ? "Importing…" : "Import table"}
        </button>
      </div>
    </form>
  );
}

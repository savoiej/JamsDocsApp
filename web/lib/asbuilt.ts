import { adminDb } from "@/lib/stripe-pay";

/**
 * The client's as-built page: /asbuilt/<projectId>.<token>.
 * The token is created in SITREP when the first drawing set is issued (prop.share). The page shows only
 * the published as-built snapshot (prop.closeout) and the revision history: never prices, proposals or notes.
 */
export type RegRow = { tag?: string; mfr?: string; model?: string; desc?: string; loc?: string; serial?: string; mac?: string; ip?: string; vlan?: string; host?: string };
export type AsBuilt = {
  firm: string; firmEmail: string; firmPhone: string; client: string; project: string; site: string; job: string;
  rev: string; at: string; reg: RegRow[]; pdf: { asset: string; name: string; size: number; pages: number } | null;
  revs: { rev: string; at: string; summary: string; approver: string }[];
};
const docJson = <T,>(row: { data?: unknown } | null): T | null => {
  if (!row?.data) return null;
  const d = row.data as { json?: string } & Record<string, unknown>;
  try { return (typeof d.json === "string" ? JSON.parse(d.json) : d) as T; } catch { return null; }
};
export async function loadAsBuilt(ref: string): Promise<AsBuilt | null> {
  const m = /^([A-Za-z0-9_-]{2,64})\.([A-Za-z0-9]{16,64})$/.exec(String(ref || ""));
  if (!m) return null;
  const db = adminDb();
  const [{ data: pj }, { data: st }] = await Promise.all([
    db.from("documents").select("data").eq("path", `projects/${m[1]}`).maybeSingle(),
    db.from("documents").select("data").eq("path", "meta/settings").maybeSingle(),
  ]);
  type P = { prop?: { share?: string; client?: string; project?: string; closeout?: { rev?: string; at?: string; reg?: RegRow[]; pdf?: AsBuilt["pdf"] };
    revs?: { rev?: string; at?: string; summary?: string; approver?: string }[] }; site?: string; job?: string };
  const p = docJson<P>(pj), P = p?.prop;
  const tok = String(P?.share || "");
  if (!P || !P.closeout || tok.length !== m[2].length) return null;
  let diff = 0;
  for (let i = 0; i < tok.length; i++) diff |= tok.charCodeAt(i) ^ m[2].charCodeAt(i);
  if (diff) return null;
  const s = docJson<{ name?: string; firm?: string; email?: string; phone?: string }>(st) || {};
  const pdf = P.closeout.pdf && /^[A-Za-z0-9_-]+\.[a-z0-9]{1,8}$/.test(String(P.closeout.pdf.asset || "")) ? P.closeout.pdf : null;
  return {
    firm: s.firm || s.name || "Jams Docs and Designs", firmEmail: s.email || "", firmPhone: s.phone || "",
    client: P.client || "", project: P.project || "", site: p?.site || "", job: p?.job || "",
    rev: String(P.closeout.rev || ""), at: String(P.closeout.at || ""), reg: (P.closeout.reg || []).slice(0, 2000), pdf,
    revs: (P.revs || []).map((r) => ({ rev: String(r.rev || ""), at: String(r.at || ""), summary: String(r.summary || ""), approver: String(r.approver || "") })).reverse(),
  };
}
const q = (v: unknown) => { const s = String(v ?? ""); return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
export function registerCsv(reg: RegRow[]) {
  const rows = [["Tag", "Make", "Model", "Description", "Location", "Serial", "MAC", "IP", "VLAN", "Hostname"],
    ...reg.map((r) => [r.tag, r.mfr, r.model, r.desc, r.loc, r.serial, r.mac, r.ip, r.vlan, r.host])];
  return "﻿" + rows.map((r) => r.map(q).join(",")).join("\r\n");
}

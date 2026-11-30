import { createHash } from "node:crypto";
import { adminDb } from "@/lib/stripe-pay";

/**
 * Equipment QR labels: /d/<projectId>.<qrToken>/<TAG> shows one device from the project's published
 * as-built (tag, make, model, location; never serials, IPs or MACs, since anyone in the building can scan it)
 * with its open service requests, and a Report a problem form that files svcreq/<id> for the office.
 * The QR token (prop.qtok) is separate from the as-built link token, so a label never opens the full set.
 */
type Reg = { tag?: string; mfr?: string; model?: string; desc?: string; loc?: string };
type Ticket = { id: string; col?: string; opened?: number; closed?: number; appt?: string; when?: string; archived?: number; issue?: string; asset?: { pj?: string; tag?: string } };
export type DevPage = { pid: string; firm: string; phone: string; email: string; client: string; site: string; project: string; dev: Reg;
  open: { id: string; status: string; when: string; issue: string }[]; pending: number };
const docJson = <T,>(row: { data?: unknown } | null | undefined): T | null => {
  if (!row?.data) return null;
  const d = row.data as { json?: string } & Record<string, unknown>;
  try { return (typeof d.json === "string" ? JSON.parse(d.json) : d) as T; } catch { return null; }
};
export const parseRef = (ref: string) => /^([A-Za-z0-9_-]{2,64})\.([A-Za-z0-9]{16,64})$/.exec(String(ref || ""));
export async function loadDevice(ref: string, tagIn: string): Promise<DevPage | null> {
  const m = parseRef(ref), tag = decodeURIComponent(String(tagIn || "")).trim().toUpperCase().slice(0, 40);
  if (!m || !tag) return null;
  const db = adminDb();
  const { data: pj } = await db.from("documents").select("data").eq("path", `projects/${m[1]}`).maybeSingle();
  type P = { site?: string; prop?: { qtok?: string; client?: string; project?: string; closeout?: { reg?: Reg[] } } };
  const p = docJson<P>(pj), P = p?.prop, tok = String(P?.qtok || "");
  if (!P || tok.length !== m[2].length) return null;
  let diff = 0;
  for (let i = 0; i < tok.length; i++) diff |= tok.charCodeAt(i) ^ m[2].charCodeAt(i);
  if (diff) return null;
  const dev = (P.closeout?.reg || []).find((r) => String(r.tag || "").toUpperCase() === tag);
  if (!dev) return null;
  const { data: meta } = await db.from("documents").select("path,data").or("path.eq.meta/settings,path.like.meta/tickets-%");
  const s = docJson<{ name?: string; phone?: string; email?: string }>((meta || []).find((r) => r.path === "meta/settings")) || {};
  const tickets = (meta || []).filter((r) => /^meta\/tickets-\d+$/.test(r.path)).flatMap((r) => docJson<Ticket[]>(r) || []);
  const mine = tickets.filter((t) => t && !t.archived && t.asset?.pj === m[1] && String(t.asset?.tag || "").toUpperCase() === tag);
  const open = mine.filter((t) => t.col !== "Completed").map((t) => ({ id: t.id, status: t.col || "Open", when: t.appt || "", issue: String(t.issue || "").slice(0, 120) }));
  const { count } = await db.from("documents").select("path", { count: "exact", head: true }).eq("collection", "svcreq").eq("data->>pj", m[1]).eq("data->>tag", tag).eq("data->>status", "new");
  return { pid: m[1], firm: s.name || "Jams Docs and Designs", phone: s.phone || "", email: s.email || "", client: P.client || "", site: p?.site || "", project: P.project || "",
    dev: { tag: dev.tag, mfr: dev.mfr, model: dev.model, desc: dev.desc, loc: dev.loc }, open, pending: count || 0 };
}
export const ipHash = (ip: string) => createHash("sha256").update("sitrep-svcreq:" + ip).digest("hex").slice(0, 24);

import { type NextRequest, NextResponse } from "next/server";
import { randomBytes } from "node:crypto";
import { adminDb } from "@/lib/stripe-pay";
import { accessFor, graph, listAccounts, m365Configured } from "@/lib/inbox-m365";
import { ipHash, loadDevice } from "@/lib/devpage";

// "Report a problem" from an equipment QR label. Files svcreq/<id> for the office (SITREP turns it into a
// service ticket) and emails the office. Public: guarded by the label's token, a honeypot field and rate limits.
export async function POST(request: NextRequest, { params }: { params: Promise<{ ref: string; tag: string }> }) {
  const { ref, tag } = await params;
  const back = (q: string) => NextResponse.redirect(new URL(`/d/${encodeURIComponent(ref)}/${encodeURIComponent(tag)}?${q}`, request.url), 303);
  const f = await request.formData().catch(() => null);
  if (!f) return back("err=form");
  if (String(f.get("website") || "")) return back("sent=1"); // a bot filled the hidden field
  const problem = String(f.get("problem") || "").trim().slice(0, 2000), name = String(f.get("name") || "").trim().slice(0, 80), contact = String(f.get("contact") || "").trim().slice(0, 120);
  const urgent = f.get("urgent") === "on";
  if (problem.length < 3) return back("err=problem");
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(contact) && String(contact).replace(/\D/g, "").length < 7) return back("err=contact");
  const d = await loadDevice(ref, tag).catch(() => null);
  if (!d) return back("err=link");
  const db = adminDb(), ip = ipHash(request.headers.get("x-forwarded-for")?.split(",")[0].trim() || "unknown"), since = new Date(Date.now() - 3600e3).toISOString();
  const [{ count: byIp }, { count: byPj }] = await Promise.all([
    db.from("documents").select("path", { count: "exact", head: true }).eq("collection", "svcreq").eq("data->>ip", ip).gte("updated_at", since),
    db.from("documents").select("path", { count: "exact", head: true }).eq("collection", "svcreq").eq("data->>pj", d.pid).gte("updated_at", since),
  ]);
  if ((byIp || 0) >= 3 || (byPj || 0) >= 15) return back("err=busy");
  const id = randomBytes(9).toString("base64url"), refNo = "R-" + id.slice(0, 6).toUpperCase();
  const row = { path: `svcreq/${id}`, collection: "svcreq", doc_id: id, updated_by: null,
    data: { id, ref: refNo, pj: d.pid, tag: d.dev.tag, model: [d.dev.mfr, d.dev.model].filter(Boolean).join(" "), loc: d.dev.loc || "", client: d.client, site: d.site, project: d.project,
      problem, name, contact, urgent, ip, status: "new", at: Date.now() } };
  const { error } = await db.from("documents").insert([row]);
  if (error) { console.error("[svcreq] insert", error.message); return back("err=save"); }
  // let the office know right away; the request is saved either way
  try {
    const to = d.email, a = m365Configured() ? (await listAccounts())[0] : null;
    if (a && to) {
      const tok = await accessFor(a);
      const text = `${urgent ? "URGENT · " : ""}Service request ${refNo} from an equipment QR label.\n\nEquipment: ${d.dev.tag} · ${row.data.model}\nWhere: ${[d.client, d.site, d.dev.loc].filter(Boolean).join(" · ")}\nFrom: ${name || "(no name)"} · ${contact}\n\n${problem}\n\nIt's in SITREP's service desk as a new ticket: https://app.jamsdocsanddesigns.com/app#service`;
      await graph(tok, "/me/sendMail", { method: "POST", body: JSON.stringify({ message: { subject: `${urgent ? "URGENT: " : ""}Service request ${refNo} · ${d.dev.tag} · ${d.client}`, body: { contentType: "Text", content: text }, toRecipients: [{ emailAddress: { address: to } }], ...(/@/.test(contact) ? { replyTo: [{ emailAddress: { address: contact, name } }] } : {}) }, saveToSentItems: false }) });
    }
  } catch (e) { console.error("[svcreq] email", (e as Error).message); }
  return back(`sent=${encodeURIComponent(refNo)}`);
}

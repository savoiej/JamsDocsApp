import { adminDb, invTotals, type Invoice } from "@/lib/stripe-pay";
import { accessFor, docId, graph, hasCalendar, listAccounts, m365Configured } from "@/lib/inbox-m365";

/**
 * Daily reminders, run once each morning by Vercel Cron (and on demand from Settings → Reminders).
 * Reads SITREP's saved data and sends, from the connected Microsoft 365 mailbox:
 *   - a morning summary to the office (today's calendar, overdue invoices, proposals waiting, urgent tickets)
 *   - a reminder to the client the day before a service appointment (opt-in)
 *   - a polite note to the client when an invoice is past due, repeated on a schedule (opt-in)
 * Every send is logged as remsent/<id> so the same reminder never goes out twice.
 */
export type RemSettings = {
  on?: boolean; tz?: string;
  digest?: { on?: boolean; to?: string; weekends?: boolean };
  visit?: { on?: boolean; subj?: string; tpl?: string };
  overdue?: { on?: boolean; first?: number; every?: number; max?: number; subj?: string; tpl?: string };
  proposal?: { on?: boolean; after?: number };
};
export const REM_DEFAULTS = {
  visitSubj: "Reminder: {firm} visit on {date} at {time}",
  visitTpl: "Hi {first},\n\nThis is a reminder that {firm} is scheduled to visit {site} on {date} at {time} for: {issue}.\n\nIf that time no longer works, just reply to this email and we'll find another.\n\nThanks,\n{firm}\n{phone}",
  overdueSubj: "Invoice {invoice} is past due",
  overdueTpl: "Hi {first},\n\nA quick reminder that invoice {invoice} for {amount} was due on {due}.{paylink}\n\nIf you've already sent payment, thank you, and please ignore this note.\n\n{firm}\n{phone}",
};
const PAY_BASE = "https://app.jamsdocsanddesigns.com/pay/";
const APP = "https://app.jamsdocsanddesigns.com/app";
const CLIENT_CAP = 25; // client emails per run, at most

type Contact = { name?: string; email?: string; primary?: boolean };
type Client = { id: string; name: string; contacts?: Contact[]; archived?: string };
type Ticket = { id: string; issue?: string; site?: string; col?: string; pri?: string; tech?: string; appt?: string; apptMin?: number; due?: string; archived?: number };
type Task = { id: string; title?: string; who?: string; col?: string; sd?: string; dd?: string };
type Proj = { id: string; archived?: string; prop?: { client?: string; project?: string; status?: string; sentAt?: string; no?: string }; tasks?: Task[] };
type Settings = { name?: string; phone?: string; email?: string; rem?: RemSettings };
export type Action = { kind: "digest" | "visit" | "overdue"; key: string; to: string; subject: string; text: string; html?: string; ref: string };
export type RunResult = { ok: boolean; today: string; tz: string; mailbox: string; actions: Action[]; sent: string[]; skipped: string[]; errors: string[] };

const parse = <T,>(row: { data?: unknown } | null | undefined): T | null => {
  if (!row?.data) return null;
  const d = row.data as { json?: string } & Record<string, unknown>;
  try { return (typeof d.json === "string" ? JSON.parse(d.json) : d) as T; } catch { return null; }
};
const esc = (s: unknown) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const usd = (n: number) => n.toLocaleString("en-US", { style: "currency", currency: "USD" });
export const localDay = (d: Date, tz: string) => new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
const addDay = (iso: string, n: number) => { const d = new Date(iso + "T12:00:00Z"); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
const dayDiff = (a: string, b: string) => Math.round((Date.parse(a + "T12:00:00Z") - Date.parse(b + "T12:00:00Z")) / 864e5);
const nice = (iso: string) => new Date(iso.slice(0, 10) + "T12:00:00Z").toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric", timeZone: "UTC" });
const niceShort = (iso: string) => new Date(iso.slice(0, 10) + "T12:00:00Z").toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
const hm = (t: string) => { const [h, m] = t.split(":").map(Number); const d = new Date(Date.UTC(2000, 0, 1, h || 0, m || 0)); return d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: "UTC" }); };
const fill = (tpl: string, v: Record<string, string>) => tpl.replace(/\{(\w+)\}/g, (m, k) => (k in v ? v[k] : m));
const okEmail = (e?: string) => !!e && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(e);
const contactOf = (c?: Client | null) => (c ? (c.contacts || []).find((x) => x.primary && okEmail(x.email)) || (c.contacts || []).find((x) => okEmail(x.email)) || null : null);

async function loadData() {
  const db = adminDb();
  const { data: meta } = await db.from("documents").select("path,data").or("path.in.(meta/settings,meta/clients,meta/invoices),path.like.meta/tickets-%");
  const get = <T,>(p: string) => parse<T>((meta || []).find((r) => r.path === p));
  const tickets = (meta || []).filter((r) => /^meta\/tickets-\d+$/.test(r.path)).sort((a, b) => a.path.localeCompare(b.path, undefined, { numeric: true })).flatMap((r) => parse<Ticket[]>(r) || []);
  const { data: pj } = await db.from("documents").select("data").eq("collection", "projects").limit(300);
  const projects = (pj || []).map((r) => parse<Proj>(r)).filter((p): p is Proj => !!p && !!p.prop);
  const { data: log } = await db.from("documents").select("data").eq("collection", "remsent").order("updated_at", { ascending: false }).limit(1000);
  return {
    settings: get<Settings>("meta/settings") || {}, clients: get<Client[]>("meta/clients") || [], invoices: get<Invoice[]>("meta/invoices") || [],
    tickets, projects, log: (log || []).map((r) => r.data as { key: string; kind: string; ref: string; at: string; to: string; subject: string }),
  };
}

/* what should go out this morning; nothing is sent here */
export async function plan(now = new Date(), opts: { digestOnly?: boolean } = {}) {
  const d = await loadData(), s = d.settings, R = s.rem || {}, tz = R.tz || "Pacific/Honolulu";
  const today = localDay(now, tz), tomorrow = addDay(today, 1), firm = s.name || "Jams Docs and Designs", phone = s.phone || "";
  const sent = new Set(d.log.map((x) => x.key)), actions: Action[] = [], notes: string[] = [];
  const clientBy = (name?: string) => d.clients.find((c) => c.name && String(name || "").toLowerCase().startsWith(c.name.toLowerCase())) || null;
  const accounts = m365Configured() ? await listAccounts().catch(() => []) : [];
  const mailbox = accounts[0]?.email || "";

  // client visit reminders: open tickets with an appointment tomorrow
  const visits: { t: Ticket; c: Client | null; who: Contact | null }[] = [];
  for (const t of d.tickets) {
    if (!t || t.archived || t.col === "Completed" || !t.appt || t.appt.slice(0, 10) !== tomorrow) continue;
    const c = clientBy(t.site), who = contactOf(c);
    visits.push({ t, c, who });
    if (!R.visit?.on || opts.digestOnly) continue;
    const key = `visit:${t.id}:${t.appt}`;
    if (sent.has(key)) continue;
    if (!who) { notes.push(`${t.id}: no client email for ${t.site || "this site"}`); continue; }
    const v = { firm, phone, first: String(who.name || "").split(" ")[0] || "there", client: c?.name || "", site: t.site || c?.name || "your site", issue: t.issue || "a service visit", date: nice(t.appt), time: hm(t.appt.slice(11, 16)), id: t.id };
    actions.push({ kind: "visit", key, to: who.email!, ref: t.id, subject: fill(R.visit.subj || REM_DEFAULTS.visitSubj, v), text: fill(R.visit.tpl || REM_DEFAULTS.visitTpl, v).replace(/\n{3,}/g, "\n\n").trim() });
  }

  // past-due invoices: first reminder after `first` days, then every `every` days, at most `max`
  const overdue: { v: Invoice; bal: number; days: number; c: Client | null }[] = [];
  const first = Math.max(0, +(R.overdue?.first ?? 1)), every = Math.max(1, +(R.overdue?.every ?? 7)), max = Math.max(1, Math.min(10, +(R.overdue?.max ?? 3)));
  for (const v of d.invoices) {
    if (!v || v.void || !v.sentAt || !v.due || v.due >= today) continue;
    const bal = invTotals(v).bal;
    if (bal <= 0.005) continue;
    const c = d.clients.find((x) => x.id === v.clientId) || null, days = dayDiff(today, v.due);
    overdue.push({ v, bal, days, c });
    if (!R.overdue?.on || opts.digestOnly || days < first) continue;
    const prev = d.log.filter((x) => x.kind === "overdue" && x.ref === v.id).sort((a, b) => b.at.localeCompare(a.at));
    if (prev.length >= max || (prev[0] && dayDiff(today, prev[0].at.slice(0, 10)) < every)) continue;
    const key = `overdue:${v.id}:${prev.length + 1}`, who = contactOf(c);
    if (sent.has(key)) continue;
    if (!who) { notes.push(`${v.no}: no email for ${c?.name || "the client"}`); continue; }
    const vals = { firm, phone, first: String(who.name || "").split(" ")[0] || "there", client: c?.name || "", invoice: v.no, amount: usd(bal), due: niceShort(v.due), days: String(days),
      paylink: v.payToken ? `\n\nYou can pay online by card or bank transfer here: ${PAY_BASE}${v.id}.${v.payToken}` : "" };
    actions.push({ kind: "overdue", key, to: who.email!, ref: v.id, subject: fill(R.overdue.subj || REM_DEFAULTS.overdueSubj, vals), text: fill(R.overdue.tpl || REM_DEFAULTS.overdueTpl, vals).replace(/\n{3,}/g, "\n\n").trim() });
  }
  actions.splice(CLIENT_CAP); // never more than this many client emails in one run

  // the morning summary
  const weekend = [0, 6].includes(new Date(today + "T12:00:00Z").getUTCDay());
  const digestTo = (R.digest?.to || s.email || mailbox || "").trim();
  if ((R.digest?.on ?? true) && (!weekend || R.digest?.weekends || opts.digestOnly) && okEmail(digestTo) && (opts.digestOnly || !sent.has(`digest:${today}`))) {
    type Row = { t: string; what: string; sub: string };
    const rows: Row[] = [];
    // Outlook, when calendar access was granted
    for (const a of accounts.filter(hasCalendar).slice(0, 2)) {
      try {
        const tok = await accessFor(a);
        const j = await graph<{ value?: { subject?: string; isAllDay?: boolean; isCancelled?: boolean; start?: { dateTime?: string }; location?: { displayName?: string } }[] }>(tok,
          "/me/calendarView?" + new URLSearchParams({ startDateTime: today + "T00:00:00", endDateTime: tomorrow + "T00:00:00", $top: "50", $orderby: "start/dateTime", $select: "subject,isAllDay,isCancelled,start,location" }),
          { headers: { prefer: `outlook.timezone="${tz}"` } });
        for (const e of j.value || []) if (!e.isCancelled) rows.push({ t: e.isAllDay ? "" : String(e.start?.dateTime || "").slice(11, 16), what: e.subject || "(No title)", sub: ["Outlook", e.location?.displayName].filter(Boolean).join(" · ") });
      } catch { notes.push(`Outlook calendar for ${a.email} didn't load`); }
    }
    for (const t of d.tickets) {
      if (!t || t.archived || t.col === "Completed") continue;
      if (t.appt && t.appt.slice(0, 10) === today) rows.push({ t: t.appt.slice(11, 16), what: `${t.id} · ${t.issue || "Service call"}`, sub: ["Service call", t.site, t.tech].filter(Boolean).join(" · ") });
      else if (!t.appt && t.due === today) rows.push({ t: "", what: `${t.id} due · ${t.issue || ""}`, sub: ["Service", t.site].filter(Boolean).join(" · ") });
    }
    for (const p of d.projects) {
      if (p.archived) continue;
      for (const k of p.tasks || []) if (k.col !== "done" && k.sd && k.sd <= today && (k.dd || k.sd) >= today) rows.push({ t: "", what: k.title || "Task", sub: ["Project", p.prop?.project, k.who].filter(Boolean).join(" · ") });
    }
    for (const v of d.invoices) if (!v.void && v.sentAt && v.due === today && invTotals(v).bal > 0.005) rows.push({ t: "", what: `${v.no} due · ${usd(invTotals(v).bal)}`, sub: "Invoice" });
    rows.sort((a, b) => (a.t || "00:00").localeCompare(b.t || "00:00"));
    const after = Math.max(1, +(R.proposal?.after ?? 5));
    const waiting = (R.proposal?.on ?? true) ? d.projects.filter((p) => !p.archived && p.prop?.status === "Sent" && p.prop?.sentAt && dayDiff(today, p.prop.sentAt.slice(0, 10)) >= after) : [];
    const urgent = d.tickets.filter((t) => t && !t.archived && t.col !== "Completed" && (t.pri === "Urgent" || t.pri === "High"));
    const owed = overdue.reduce((a, x) => a + x.bal, 0);
    const tomorrowVisits = visits.length;
    const lines: string[] = [`Good morning. Here's ${nice(today)} for ${firm}.`, ""];
    lines.push(rows.length ? "TODAY" : "Nothing on the calendar today.");
    rows.forEach((r) => lines.push(`  ${r.t ? hm(r.t).padEnd(9) : "All day  "}${r.what}${r.sub ? ` (${r.sub})` : ""}`));
    if (tomorrowVisits) lines.push("", `TOMORROW: ${tomorrowVisits} service ${tomorrowVisits === 1 ? "visit" : "visits"}${R.visit?.on ? "; clients get a reminder this morning" : ""}`);
    if (overdue.length) { lines.push("", `OVERDUE INVOICES: ${overdue.length}, ${usd(owed)} in all`); overdue.slice(0, 10).forEach((o) => lines.push(`  ${o.v.no} · ${o.c?.name || ""} · ${usd(o.bal)} · ${o.days} days late`)); }
    if (waiting.length) { lines.push("", `PROPOSALS WAITING ON A SIGNATURE (sent ${after}+ days ago)`); waiting.slice(0, 10).forEach((p) => lines.push(`  ${p.prop?.client || ""} · ${p.prop?.project || ""} · sent ${niceShort(p.prop!.sentAt!)}`)); }
    if (urgent.length) lines.push("", `URGENT OR HIGH-PRIORITY TICKETS OPEN: ${urgent.length}`);
    if (notes.length) { lines.push("", "COULDN'T SEND"); notes.forEach((n) => lines.push("  " + n)); }
    lines.push("", `Open the calendar: ${APP}#calendar`);
    const sec = (title: string, body: string) => `<h3 style="font:600 13px/1.3 Arial,sans-serif;letter-spacing:.05em;text-transform:uppercase;color:#4373C4;margin:22px 0 8px">${title}</h3>${body}`;
    const li = (a: string, b?: string) => `<tr><td style="padding:6px 12px 6px 0;color:#5B6478;white-space:nowrap;vertical-align:top;font:14px Arial,sans-serif">${a}</td><td style="padding:6px 0;font:14px Arial,sans-serif;color:#17171C">${b || ""}</td></tr>`;
    const html = `<div style="background:#EEF3FB;padding:24px 12px"><div style="max-width:620px;margin:0 auto;background:#fff;border-radius:12px;overflow:hidden;border:1px solid #DCE4F2">
      <div style="background:#1F3561;border-bottom:4px solid #88E040;padding:16px 22px;color:#fff;font:700 18px Arial,sans-serif">${esc(firm)} · ${esc(nice(today))}</div><div style="padding:6px 22px 22px">
      ${sec("Today", rows.length ? `<table style="border-collapse:collapse;width:100%">${rows.map((r) => li(r.t ? hm(r.t) : "All day", `<b>${esc(r.what)}</b>${r.sub ? `<br><span style="color:#5B6478">${esc(r.sub)}</span>` : ""}`)).join("")}</table>` : `<p style="font:14px Arial,sans-serif;color:#5B6478;margin:0">Nothing on the calendar today.</p>`)}
      ${tomorrowVisits ? sec("Tomorrow", `<p style="font:14px Arial,sans-serif;margin:0">${tomorrowVisits} service ${tomorrowVisits === 1 ? "visit" : "visits"}${R.visit?.on ? ". Clients get a reminder this morning." : "."}</p>`) : ""}
      ${overdue.length ? sec(`Overdue invoices · ${usd(owed)}`, `<table style="border-collapse:collapse;width:100%">${overdue.slice(0, 10).map((o) => li(esc(o.v.no), `${esc(o.c?.name || "")} · <b>${usd(o.bal)}</b> · ${o.days} days late`)).join("")}</table>`) : ""}
      ${waiting.length ? sec("Proposals waiting on a signature", `<table style="border-collapse:collapse;width:100%">${waiting.slice(0, 10).map((p) => li("Sent " + esc(niceShort(p.prop!.sentAt!)), `${esc(p.prop?.client || "")} · ${esc(p.prop?.project || "")}`)).join("")}</table>`) : ""}
      ${urgent.length ? sec("Service", `<p style="font:14px Arial,sans-serif;margin:0">${urgent.length} urgent or high-priority ${urgent.length === 1 ? "ticket is" : "tickets are"} open.</p>`) : ""}
      ${notes.length ? sec("Couldn't send", `<ul style="font:14px Arial,sans-serif;margin:0;padding-left:18px">${notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>`) : ""}
      <p style="margin:24px 0 0"><a href="${APP}#calendar" style="background:#4373C4;color:#fff;text-decoration:none;font:600 14px Arial,sans-serif;padding:10px 16px;border-radius:8px;display:inline-block">Open the calendar</a></p></div></div></div>`;
    actions.unshift({ kind: "digest", key: opts.digestOnly ? `digest-test:${now.toISOString()}` : `digest:${today}`, to: digestTo, ref: today, subject: `Today at ${firm} · ${niceShort(today)}`, text: lines.join("\n"), html });
  }
  return { today, tz, mailbox, actions, notes, master: !!R.on };
}

/* send what plan() found and log each send; dry runs send nothing */
export async function run(opts: { dry?: boolean; digestOnly?: boolean; now?: Date } = {}): Promise<RunResult> {
  const p = await plan(opts.now || new Date(), { digestOnly: opts.digestOnly });
  const res: RunResult = { ok: true, today: p.today, tz: p.tz, mailbox: p.mailbox, actions: p.actions, sent: [], skipped: [], errors: [] };
  if (opts.dry) return res;
  if (!p.master && !opts.digestOnly) { res.skipped.push("Reminders are turned off in Settings."); return res; }
  const accounts = m365Configured() ? await listAccounts().catch(() => []) : [];
  const a = accounts[0];
  if (!a) { res.ok = false; res.errors.push("No Microsoft 365 mailbox is connected."); return res; }
  let tok: string;
  try { tok = await accessFor(a); } catch (e) { res.ok = false; res.errors.push("Microsoft sign-in: " + (e as Error).message); return res; }
  const db = adminDb();
  for (const x of p.actions) {
    try {
      await graph(tok, "/me/sendMail", { method: "POST", body: JSON.stringify({ message: { subject: x.subject, body: x.html ? { contentType: "HTML", content: x.html } : { contentType: "Text", content: x.text }, toRecipients: [{ emailAddress: { address: x.to } }] }, saveToSentItems: true }) });
      const id = docId("rem:" + x.key);
      await db.from("documents").upsert([{ path: `remsent/${id}`, collection: "remsent", doc_id: id, updated_by: null, data: { key: x.key, kind: x.kind, ref: x.ref, to: x.to, subject: x.subject, at: new Date().toISOString() } }], { onConflict: "path" });
      res.sent.push(`${x.kind} → ${x.to}`);
    } catch (e) {
      res.ok = false;
      res.errors.push(`${x.kind} to ${x.to}: ${(e as Error).message}`);
    }
  }
  return res;
}

export async function recentSends(limit = 30) {
  const { data } = await adminDb().from("documents").select("data").eq("collection", "remsent").order("updated_at", { ascending: false }).limit(limit);
  return (data || []).map((r) => r.data as { kind: string; to: string; subject: string; at: string });
}

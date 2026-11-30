import { type NextRequest, NextResponse } from "next/server";
import { accessFor, graph, hasCalendar, listAccounts, m365Configured, staff } from "@/lib/inbox-m365";

// The Outlook calendar for SITREP's Calendar screen.
// GET ?start&end&tz: events in a range from every connected account that allowed calendar access.
// POST: create an event (invitations go to the attendees given; nothing is sent without them).
export const maxDuration = 30;
type GAddr = { emailAddress?: { name?: string; address?: string } };
type GEv = {
  id: string; subject?: string; isAllDay?: boolean; isCancelled?: boolean; showAs?: string; webLink?: string; bodyPreview?: string;
  start?: { dateTime?: string }; end?: { dateTime?: string }; location?: { displayName?: string }; organizer?: GAddr; attendees?: GAddr[];
  onlineMeeting?: { joinUrl?: string } | null;
};
const tzOk = (tz: string) => { try { new Intl.DateTimeFormat("en-US", { timeZone: tz }); return true; } catch { return false; } };
const isoOk = (s: string) => /^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?$/.test(s);

export async function GET(request: NextRequest) {
  if (!(await staff())) return NextResponse.json({ message: "Not allowed." }, { status: 403 });
  if (!m365Configured()) return NextResponse.json({ configured: false, accounts: [], events: [] });
  const q = request.nextUrl.searchParams, start = q.get("start") || "", end = q.get("end") || "", tz = q.get("tz") || "UTC";
  if (!isoOk(start) || !isoOk(end) || !tzOk(tz)) return NextResponse.json({ message: "Bad range." }, { status: 400 });
  const span = (Date.parse(end) - Date.parse(start)) / 864e5;
  if (!(span > 0 && span <= 62)) return NextResponse.json({ message: "Ask for at most 62 days at a time." }, { status: 400 });
  const all = await listAccounts().catch(() => []);
  const accounts: { id: string; email: string; ok: boolean; error?: string }[] = [];
  const events: unknown[] = [];
  for (const a of all) {
    if (!hasCalendar(a)) { accounts.push({ id: a.id, email: a.email, ok: false, error: "reconnect" }); continue; }
    try {
      const tok = await accessFor(a);
      let url: string | undefined = "/me/calendarView?" + new URLSearchParams({ startDateTime: start, endDateTime: end, $top: "250", $orderby: "start/dateTime",
        $select: "id,subject,isAllDay,isCancelled,showAs,webLink,bodyPreview,start,end,location,organizer,attendees,onlineMeeting" });
      for (let page = 0; url && page < 4; page++) {
        const j: { value?: GEv[]; "@odata.nextLink"?: string } = await graph(tok, url, { headers: { prefer: `outlook.timezone="${tz}", outlook.body-content-type="text"` } });
        for (const e of j.value || []) {
          if (e.isCancelled) continue;
          events.push({ id: e.id, acct: a.id, mailbox: a.email, title: e.subject || "(No title)", allDay: !!e.isAllDay,
            start: String(e.start?.dateTime || "").slice(0, 16), end: String(e.end?.dateTime || "").slice(0, 16),
            location: e.location?.displayName || "", showAs: e.showAs || "", link: e.webLink || "", join: e.onlineMeeting?.joinUrl || "",
            preview: String(e.bodyPreview || "").slice(0, 400), organizer: String(e.organizer?.emailAddress?.address || "").toLowerCase(),
            attendees: (e.attendees || []).map((x) => ({ name: x.emailAddress?.name || "", email: String(x.emailAddress?.address || "").toLowerCase() })).filter((x) => x.email).slice(0, 30) });
        }
        url = j["@odata.nextLink"];
      }
      accounts.push({ id: a.id, email: a.email, ok: true });
    } catch (e) {
      accounts.push({ id: a.id, email: a.email, ok: false, error: (e as Error).message.slice(0, 200) });
    }
  }
  return NextResponse.json({ configured: true, accounts, events });
}

export async function POST(request: NextRequest) {
  if (!(await staff())) return NextResponse.json({ message: "Not allowed." }, { status: 403 });
  if (!m365Configured()) return NextResponse.json({ message: "Microsoft 365 isn't set up on this site yet." }, { status: 503 });
  const b = (await request.json().catch(() => ({}))) as { account?: string; title?: string; start?: string; end?: string; allDay?: boolean; tz?: string;
    location?: string; notes?: string; attendees?: string[]; online?: boolean };
  const title = String(b.title || "").trim().slice(0, 250), start = String(b.start || ""), end = String(b.end || ""), tz = String(b.tz || "UTC");
  if (!title) return NextResponse.json({ message: "Give the event a title." }, { status: 400 });
  if (!isoOk(start) || !isoOk(end) || !tzOk(tz) || Date.parse(end) <= Date.parse(start)) return NextResponse.json({ message: "Check the start and end times." }, { status: 400 });
  const attendees = (Array.isArray(b.attendees) ? b.attendees : []).map((x) => String(x).trim().toLowerCase()).filter((x) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(x)).slice(0, 20);
  const all = await listAccounts().catch(() => []);
  const a = all.find((x) => x.id === b.account && hasCalendar(x)) || all.find(hasCalendar);
  if (!a) return NextResponse.json({ message: "Calendar access isn't turned on. Reconnect your Microsoft 365 mailbox under Client inbox → Connect accounts." }, { status: 400 });
  const day = (s: string) => s.slice(0, 10) + "T00:00:00";
  const full = (s: string) => (s.length === 16 ? s + ":00" : s);
  try {
    const tok = await accessFor(a);
    const e = await graph<GEv>(tok, "/me/events", { method: "POST", headers: { prefer: `outlook.timezone="${tz}"` }, body: JSON.stringify({
      subject: title, isAllDay: !!b.allDay,
      start: { dateTime: b.allDay ? day(start) : full(start), timeZone: tz }, end: { dateTime: b.allDay ? day(end) : full(end), timeZone: tz },
      ...(b.location ? { location: { displayName: String(b.location).slice(0, 250) } } : {}),
      ...(b.notes ? { body: { contentType: "text", content: String(b.notes).slice(0, 8000) } } : {}),
      attendees: attendees.map((address) => ({ emailAddress: { address }, type: "required" })),
      ...(b.online ? { isOnlineMeeting: true, onlineMeetingProvider: "teamsForBusiness" } : {}),
    }) });
    return NextResponse.json({ ok: true, id: e.id, link: e.webLink || "", invited: attendees.length });
  } catch (e) {
    return NextResponse.json({ message: (e as Error).message }, { status: 502 });
  }
}

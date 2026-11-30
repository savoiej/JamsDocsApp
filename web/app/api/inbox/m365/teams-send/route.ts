import { type NextRequest, NextResponse } from "next/server";
import { adminDb } from "@/lib/stripe-pay";
import { accessFor, docId, graph, hasTeams, listAccounts, m365Configured, staff } from "@/lib/inbox-m365";
import { teamsKey } from "@/lib/inbox-teams";

// Posts a reply into a client's Teams chat as the signed-in person, and records it so every office device sees it.
export async function POST(request: NextRequest) {
  if (!(await staff())) return NextResponse.json({ message: "Not allowed." }, { status: 403 });
  if (!m365Configured()) return NextResponse.json({ message: "Microsoft 365 isn't set up on this site yet." }, { status: 503 });
  const b = (await request.json().catch(() => ({}))) as { account?: string; chat?: string; text?: string };
  const text = String(b.text || "").trim().slice(0, 20000), chat = String(b.chat || "").trim();
  if (!text) return NextResponse.json({ message: "Write a reply first." }, { status: 400 });
  if (!/^19:[^\s/]+$/.test(chat)) return NextResponse.json({ message: "Which Teams chat? Reply to a conversation that came in from Teams." }, { status: 400 });
  const accounts = await listAccounts().catch(() => []);
  const a = accounts.find((x) => x.id === b.account && hasTeams(x)) || accounts.find(hasTeams);
  if (!a) return NextResponse.json({ message: "Teams isn't turned on. Reconnect your Microsoft 365 mailbox under Connect accounts." }, { status: 400 });
  try {
    const tok = await accessFor(a);
    const esc = text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/\n/g, "<br>");
    const m = await graph<{ id?: string; createdDateTime?: string }>(tok, `/chats/${encodeURIComponent(chat)}/messages`, { method: "POST", body: JSON.stringify({ body: { contentType: "html", content: esc } }) });
    if (m.id) {
      const id = docId(teamsKey(chat, m.id));
      await adminDb().from("documents").upsert([{ path: `inboxmsg/${id}`, collection: "inboxmsg", doc_id: id, updated_by: null,
        data: { id, ch: "teams", src: "m365", account: a.id, mailbox: a.email, dir: "out", msgId: m.id, chat, conv: `teams:${chat}`, subject: "", name: a.name || "", addr: "", to: [], text, att: false, at: Date.parse(m.createdDateTime || "") || Date.now() } }],
        { onConflict: "path", ignoreDuplicates: true });
    }
    return NextResponse.json({ ok: true, id: m.id ? docId(teamsKey(chat, m.id)) : "", msgId: m.id || "" });
  } catch (e) {
    return NextResponse.json({ message: (e as Error).message }, { status: 502 });
  }
}

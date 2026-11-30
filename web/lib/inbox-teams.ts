import { adminDb } from "@/lib/stripe-pay";
import { type Account, docId, graph } from "@/lib/inbox-m365";

/**
 * Teams chats for the SITREP client inbox, read with the same Microsoft sign-in as email.
 * Each sync lists the person's chats newest first, stops at the first chat with nothing new, and stores
 * each new message as inboxmsg/<id> (ch "teams"). The app matches a chat to a client by the email
 * addresses of the people in it. Channel posts aren't read.
 */
type Member = { userId?: string; email?: string; displayName?: string };
type Chat = { id: string; topic?: string | null; chatType?: string; lastMessagePreview?: { createdDateTime?: string } | null };
type Msg = {
  id: string; messageType?: string; createdDateTime?: string; deletedDateTime?: string | null;
  from?: { user?: { id?: string; displayName?: string } | null; application?: unknown } | null;
  body?: { contentType?: string; content?: string }; attachments?: { name?: string }[];
};

/* Teams message HTML to plain text */
export function teamsText(html: string) {
  return String(html || "")
    .replace(/<attachment[^>]*><\/attachment>/gi, "")
    .replace(/<br\s*\/?>/gi, "\n").replace(/<\/(p|div|li|h\d)>/gi, "\n").replace(/<li[^>]*>/gi, "• ")
    .replace(/<[^>]+>/g, "")
    .replace(/&nbsp;/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&")
    .replace(/\n{3,}/g, "\n\n").trim().slice(0, 8000);
}
export const teamsKey = (chat: string, msg: string) => `teams:${chat}:${msg}`;

export async function syncTeams(tok: string, a: Account) {
  const db = adminDb();
  const since = a.teams_sync ? Date.parse(a.teams_sync) - 10 * 60e3 : Date.now() - 14 * 864e5;
  const me = a.ms_user || (await graph<{ id: string }>(tok, "/me?$select=id")).id;
  let n = 0, url: string | undefined = "/me/chats?" + new URLSearchParams({ $expand: "lastMessagePreview", $orderby: "lastMessagePreview/createdDateTime desc", $top: "50" });
  const chats: Chat[] = [];
  for (let page = 0; url && page < 4; page++) {
    const j: { value?: Chat[]; "@odata.nextLink"?: string } = await graph(tok, url);
    let older = false;
    for (const c of j.value || []) {
      const t = Date.parse(c.lastMessagePreview?.createdDateTime || "");
      if (!t || t < since) { older = true; break; }
      chats.push(c);
    }
    url = older ? undefined : j["@odata.nextLink"];
  }
  for (const c of chats.slice(0, 60)) {
    const mj = await graph<{ value?: Member[] }>(tok, `/chats/${encodeURIComponent(c.id)}/members`).catch(() => ({ value: [] as Member[] }));
    const members = mj.value || [];
    const others = members.filter((m) => m.userId !== me);
    const emailOf = (uid?: string) => String(members.find((m) => m.userId === uid)?.email || "").toLowerCase();
    const otherEmails = others.map((m) => String(m.email || "").toLowerCase()).filter(Boolean);
    const subject = c.topic || others.map((m) => m.displayName).filter(Boolean).join(", ") || "Teams chat";
    let murl: string | undefined = `/chats/${encodeURIComponent(c.id)}/messages?` + new URLSearchParams({ $top: "50", $orderby: "lastModifiedDateTime desc", $filter: `lastModifiedDateTime gt ${new Date(since).toISOString()}` });
    for (let page = 0; murl && page < 4; page++) {
      const j: { value?: Msg[]; "@odata.nextLink"?: string } = await graph(tok, murl);
      const rows = (j.value || [])
        .filter((m) => m.messageType === "message" && !m.deletedDateTime && m.from?.user?.id && Date.parse(m.createdDateTime || "") >= since)
        .map((m) => {
          const mine = m.from!.user!.id === me;
          const files = (m.attachments || []).filter((x) => x.name).map((x) => `(file: ${x.name}, open Teams to view)`).join("\n");
          const text = [m.body?.contentType === "html" ? teamsText(m.body?.content || "") : String(m.body?.content || "").trim(), files].filter(Boolean).join("\n");
          const id = docId(teamsKey(c.id, m.id));
          return { path: `inboxmsg/${id}`, collection: "inboxmsg", doc_id: id, updated_by: null,
            data: { id, ch: "teams", src: "m365", account: a.id, mailbox: a.email, dir: mine ? "out" : "in", msgId: m.id, chat: c.id, conv: `teams:${c.id}`, chatType: c.chatType || "",
              subject, name: m.from!.user!.displayName || "", addr: mine ? otherEmails[0] || "" : emailOf(m.from!.user!.id), to: mine ? otherEmails : [a.email],
              text, att: !!files, at: Date.parse(m.createdDateTime || "") || Date.now() } };
        })
        .filter((r) => r.data.text);
      if (rows.length) {
        const { error } = await db.from("documents").upsert(rows, { onConflict: "path", ignoreDuplicates: true });
        if (error) throw new Error(error.message);
        n += rows.length;
      }
      murl = j["@odata.nextLink"];
    }
  }
  return { n, me };
}

import { type NextRequest, NextResponse } from "next/server";
import { adminDb } from "@/lib/stripe-pay";
import { docId, staff } from "@/lib/inbox-m365";
import { channelInfo, slackApi, slackConfigured, slackKey } from "@/lib/inbox-slack";

// Posts a reply into a client's Slack channel as the SITREP app, and records it so every office device sees it.
export async function POST(request: NextRequest) {
  const s = await staff();
  if (!s) return NextResponse.json({ message: "Not allowed." }, { status: 403 });
  if (!slackConfigured()) return NextResponse.json({ message: "Slack isn't set up on this site yet." }, { status: 503 });
  const b = (await request.json().catch(() => ({}))) as { channel?: string; text?: string; thread?: string };
  const text = String(b.text || "").trim().slice(0, 3900), channel = String(b.channel || "").trim(), thread = String(b.thread || "").trim();
  if (!text) return NextResponse.json({ message: "Write a reply first." }, { status: 400 });
  if (!/^[CG][A-Z0-9]{6,}$/.test(channel)) return NextResponse.json({ message: "Which Slack channel? Reply to a conversation that came in from Slack." }, { status: 400 });
  const sender = String(s.profile?.full_name || "").trim();
  try {
    const j = await slackApi<{ ts?: string }>("chat.postMessage", {
      channel, text, unfurl_links: false, unfurl_media: false,
      ...(/^\d+\.\d+$/.test(thread) ? { thread_ts: thread } : {}),
    }, true);
    const ts = j.ts || String(Date.now() / 1000);
    const ch = await channelInfo(channel);
    const id = docId(slackKey(channel, ts));
    await adminDb().from("documents").upsert([{ path: `inboxmsg/${id}`, collection: "inboxmsg", doc_id: id, updated_by: null,
      data: { id, ch: "slack", src: "slack", dir: "out", msgId: `${channel}:${ts}`, conv: `slack:${channel}`, thread: /^\d+\.\d+$/.test(thread) ? thread : "",
        subject: "#" + ch.name, name: sender, addr: "#" + ch.name, email: "", ext: ch.ext, to: ["#" + ch.name], text, att: false, at: Date.now() } }], { onConflict: "path", ignoreDuplicates: true });
    return NextResponse.json({ ok: true, id, ts, channel: "#" + ch.name });
  } catch (e) {
    return NextResponse.json({ message: (e as Error).message }, { status: 502 });
  }
}

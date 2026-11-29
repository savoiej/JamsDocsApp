import { type NextRequest, NextResponse } from "next/server";
import { adminDb } from "@/lib/stripe-pay";
import { docId } from "@/lib/inbox-m365";
import { channelInfo, slackKey, slackSigOk, slackText, userInfo } from "@/lib/inbox-slack";

// Slack's Events API. Every call must carry Slack's signature over the raw body, checked before anything is read.
// Answers Slack's one-time url_verification, then stores each channel message the SITREP app can see.
export const runtime = "nodejs";

type SlackFile = { name?: string; title?: string };
type Ev = {
  type?: string; subtype?: string; channel?: string; channel_type?: string; user?: string; bot_id?: string; app_id?: string;
  text?: string; ts?: string; thread_ts?: string; team?: string; user_team?: string; files?: SlackFile[];
  user_profile?: { real_name?: string; display_name?: string };
};
// message subtypes that are real messages people wrote; joins, renames, edits and deletes are skipped
const KEEP = new Set(["", "file_share", "thread_broadcast", "me_message"]);

export async function POST(request: NextRequest) {
  const raw = await request.text();
  // During setup the app is created before its signing secret is in Vercel, and Slack checks the URL right away.
  // Until SLACK_SIGNING_SECRET is set, only that check is answered (it just repeats Slack's own challenge); nothing is stored.
  if (!process.env.SLACK_SIGNING_SECRET) {
    try {
      const b = JSON.parse(raw) as { type?: string; challenge?: string };
      if (b.type === "url_verification" && typeof b.challenge === "string") return new NextResponse(b.challenge.slice(0, 200), { status: 200, headers: { "content-type": "text/plain" } });
    } catch {}
    return NextResponse.json({ error: "Slack isn't set up on this site yet." }, { status: 503 });
  }
  if (!slackSigOk(raw, request.headers.get("x-slack-request-timestamp"), request.headers.get("x-slack-signature"))) {
    console.warn("[slack-events] rejected: signature did not match SLACK_SIGNING_SECRET (or the request was too old)");
    return NextResponse.json({ error: "bad signature" }, { status: 401 });
  }
  let body: { type?: string; challenge?: string; team_id?: string; api_app_id?: string; event?: Ev };
  try { body = JSON.parse(raw); } catch { return NextResponse.json({ ok: true }); }
  if (body.type === "url_verification") return new NextResponse(body.challenge || "", { status: 200, headers: { "content-type": "text/plain" } });
  const e = body.event;
  if (body.type !== "event_callback" || !e || e.type !== "message" || !e.channel || !e.ts) return NextResponse.json({ ok: true });
  if (!KEEP.has(e.subtype || "")) return NextResponse.json({ ok: true });
  if (e.channel_type === "im" || e.channel_type === "mpim") return NextResponse.json({ ok: true });
  // SITREP's own replies are stored by the send route
  if (e.app_id && e.app_id === body.api_app_id) return NextResponse.json({ ok: true });

  try {
    const ch = await channelInfo(e.channel);
    const fromTeam = e.user_team || e.team || "";
    const ours = !!e.bot_id || !fromTeam || fromTeam === body.team_id;
    const who = e.user ? await userInfo(e.user) : { name: "", email: "" };
    const name = e.user_profile?.real_name || e.user_profile?.display_name || who.name || (e.bot_id ? "App" : "");
    const files = (e.files || []).map((f) => `(file: ${f.title || f.name || "file"}, open Slack to view)`).join("\n");
    const text = [await slackText(e.text || ""), files].filter(Boolean).join("\n");
    if (!text.trim()) return NextResponse.json({ ok: true });
    const key = slackKey(e.channel, e.ts), id = docId(key);
    const row = { path: `inboxmsg/${id}`, collection: "inboxmsg", doc_id: id, updated_by: null,
      data: { id, ch: "slack", src: "slack", dir: ours ? "out" : "in", msgId: `${e.channel}:${e.ts}`, conv: `slack:${e.channel}`, thread: e.thread_ts || "",
        subject: "#" + ch.name, name, addr: "#" + ch.name, email: who.email, ext: ch.ext, to: [], text, att: !!e.files?.length, at: Math.round(Number(e.ts) * 1000) || Date.now() } };
    const { error } = await adminDb().from("documents").upsert([row], { onConflict: "path", ignoreDuplicates: true });
    if (error) throw new Error(error.message);
    console.info(`[slack-events] stored a message from #${ch.name}`);
  } catch (err) {
    console.error("[slack-events] error:", (err as Error).message);
    // a 500 makes Slack retry; the same message keeps the same id, so a retry can't duplicate it
    return NextResponse.json({ error: (err as Error).message }, { status: 500 });
  }
  return NextResponse.json({ ok: true });
}

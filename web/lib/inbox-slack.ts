import { createHmac, timingSafeEqual } from "node:crypto";

/**
 * Slack for the SITREP client inbox.
 * A Slack app ("SITREP") is installed in the office workspace. Invite it to the channels you share
 * with clients (Slack Connect or your own #client-… channels). Slack posts every message in those
 * channels to /api/inbox/slack/events, which checks Slack's signature and stores it as inboxmsg/<id>
 * (office staff only, like email and WhatsApp). The app matches a channel to a client by a saved
 * rule (#channel-name), by the sender's email, or by the client's name in the channel name.
 * Replies are posted into the channel by the SITREP app through /api/inbox/slack/send.
 *
 * Environment (Vercel, Production, Sensitive):
 *   SLACK_BOT_TOKEN       Bot User OAuth Token (xoxb-…) from the app's OAuth & Permissions page
 *   SLACK_SIGNING_SECRET  Signing Secret from the app's Basic Information page
 *   SUPABASE_SERVICE_ROLE_KEY  server-only database key (stores incoming messages)
 */
export const SLACK_KEYS = ["SLACK_BOT_TOKEN", "SLACK_SIGNING_SECRET", "SUPABASE_SERVICE_ROLE_KEY"] as const;
export const slackMissing = () => SLACK_KEYS.filter((k) => !process.env[k]);
export const slackConfigured = () => slackMissing().length === 0;

const slackErr = (msg: string, code?: string) => Object.assign(new Error(msg), { code }) as Error & { code?: string };
const HINT: Record<string, string> = {
  invalid_auth: "SLACK_BOT_TOKEN isn't a working token. Copy the Bot User OAuth Token (xoxb-…) again and redeploy.",
  not_authed: "SLACK_BOT_TOKEN is empty in Vercel.",
  account_inactive: "The SITREP app was uninstalled from the workspace. Reinstall it and copy the new Bot User OAuth Token.",
  token_revoked: "The Slack token was revoked. Reinstall the SITREP app and copy the new Bot User OAuth Token.",
  not_in_channel: "SITREP isn't in that channel. In Slack, type /invite @SITREP in the channel.",
  channel_not_found: "Slack can't find that channel, or SITREP isn't in it. Type /invite @SITREP in the channel.",
  missing_scope: "The Slack app is missing a permission. Reinstall it from the manifest, then copy the new token.",
  restricted_action: "This channel doesn't allow apps to post. A workspace admin can change that.",
};

/* Calls a Slack Web API method. GET-style methods take a query; the rest take JSON. */
export async function slackApi<T = Record<string, unknown>>(method: string, args: Record<string, string | number | boolean | undefined> = {}, post = false): Promise<T> {
  const token = (process.env.SLACK_BOT_TOKEN || "").replace(/\s+/g, "");
  if (!token) throw slackErr(HINT.not_authed, "not_authed");
  if (!token.startsWith("xoxb-")) throw slackErr("SLACK_BOT_TOKEN should start with xoxb-. Copy the Bot User OAuth Token from the app's OAuth & Permissions page.");
  const clean = Object.fromEntries(Object.entries(args).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)]));
  let r: Response;
  try {
    r = post
      ? await fetch(`https://slack.com/api/${method}`, { method: "POST", headers: { authorization: `Bearer ${token}`, "content-type": "application/json; charset=utf-8" }, body: JSON.stringify(args), cache: "no-store" })
      : await fetch(`https://slack.com/api/${method}?${new URLSearchParams(clean)}`, { headers: { authorization: `Bearer ${token}` }, cache: "no-store" });
  } catch {
    throw slackErr("Couldn't reach Slack. Try again in a minute.");
  }
  const j = (await r.json().catch(() => ({ ok: false, error: `http_${r.status}` }))) as { ok?: boolean; error?: string; needed?: string } & T;
  if (!j.ok) {
    const code = j.error || "unknown_error";
    throw slackErr((HINT[code] || `Slack answered ${code}`) + (code === "missing_scope" && j.needed ? ` (needs ${j.needed})` : ""), code);
  }
  return j;
}

/* Slack signs "v0:<timestamp>:<raw body>" with the signing secret; refuse anything older than 5 minutes. */
export function slackSigOk(raw: string, ts: string | null, sig: string | null) {
  const secret = (process.env.SLACK_SIGNING_SECRET || "").trim();
  if (!secret || !ts || !sig || !sig.startsWith("v0=")) return false;
  if (!/^\d+$/.test(ts) || Math.abs(Date.now() / 1000 - Number(ts)) > 300) return false;
  const want = Buffer.from("v0=" + createHmac("sha256", secret).update(`v0:${ts}:${raw}`, "utf8").digest("hex"));
  const got = Buffer.from(sig);
  return want.length === got.length && timingSafeEqual(want, got);
}

/* small caches; a warm function keeps them between calls */
const CH = new Map<string, { at: number; name: string; ext: boolean }>();
const US = new Map<string, { at: number; name: string; email: string }>();
const FRESH = 6 * 3600e3;
export async function channelInfo(id: string) {
  const c = CH.get(id);
  if (c && Date.now() - c.at < FRESH) return c;
  try {
    const j = await slackApi<{ channel?: { name?: string; is_ext_shared?: boolean; is_shared?: boolean; is_im?: boolean } }>("conversations.info", { channel: id });
    const v = { at: Date.now(), name: j.channel?.name || id, ext: !!(j.channel?.is_ext_shared || j.channel?.is_shared) };
    CH.set(id, v);
    return v;
  } catch {
    return { at: 0, name: id, ext: false };
  }
}
export async function userInfo(id: string) {
  const u = US.get(id);
  if (u && Date.now() - u.at < FRESH) return u;
  try {
    const j = await slackApi<{ user?: { real_name?: string; name?: string; profile?: { display_name?: string; real_name?: string; email?: string } } }>("users.info", { user: id });
    const p = j.user?.profile || {};
    const v = { at: Date.now(), name: p.real_name || p.display_name || j.user?.real_name || j.user?.name || "", email: String(p.email || "").toLowerCase() };
    US.set(id, v);
    return v;
  } catch {
    return { at: 0, name: "", email: "" };
  }
}

/* Slack's markup to plain text: <@U123> → @Name, <#C1|name> → #name, <url|label> → label (url) */
export async function slackText(t: string) {
  let s = String(t || "");
  const ids = [...new Set([...s.matchAll(/<@([UW][A-Z0-9]+)(?:\|[^>]*)?>/g)].map((m) => m[1]))].slice(0, 8);
  for (const id of ids) {
    const n = (await userInfo(id)).name || "someone";
    s = s.split(new RegExp(`<@${id}(?:\\|[^>]*)?>`)).join("@" + n);
  }
  return s
    .replace(/<#[A-Z0-9]+\|([^>]*)>/g, "#$1")
    .replace(/<!(here|channel|everyone)[^>]*>/g, "@$1")
    .replace(/<!subteam\^[A-Z0-9]+\|([^>]*)>/g, "$1")
    .replace(/<(mailto:)?([^|>]+)\|([^>]+)>/g, (_m, _mt, url, label) => (label === url ? label : `${label} (${url})`))
    .replace(/<([^>]+)>/g, "$1")
    .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");
}

/* the id a Slack message is stored under; the send route and the events route agree on it */
export const slackKey = (channel: string, ts: string) => `slack:${channel}:${ts}`;

import { NextResponse } from "next/server";
import { staff } from "@/lib/inbox-m365";
import { slackApi, slackConfigured, slackMissing } from "@/lib/inbox-slack";

// Is Slack set up: which workspace, and which channels the SITREP app has been invited to.
let cached: { at: number; team: string; url: string; channels: { id: string; name: string; ext: boolean; priv: boolean }[] } | null = null;
export async function GET(request: Request) {
  if (!(await staff())) return NextResponse.json({ message: "Not allowed." }, { status: 403 });
  if (!slackConfigured()) return NextResponse.json({ configured: false, missing: slackMissing() });
  const fresh = new URL(request.url).searchParams.has("fresh");
  try {
    if (!cached || fresh || Date.now() - cached.at > 5 * 60e3) {
      const me = await slackApi<{ team?: string; url?: string }>("auth.test");
      const channels: { id: string; name: string; ext: boolean; priv: boolean }[] = [];
      let cursor = "";
      for (let page = 0; page < 5; page++) {
        const j = await slackApi<{ channels?: { id: string; name?: string; is_ext_shared?: boolean; is_shared?: boolean; is_private?: boolean }[]; response_metadata?: { next_cursor?: string } }>(
          "users.conversations", { types: "public_channel,private_channel", exclude_archived: true, limit: 200, cursor });
        for (const c of j.channels || []) channels.push({ id: c.id, name: c.name || c.id, ext: !!(c.is_ext_shared || c.is_shared), priv: !!c.is_private });
        cursor = j.response_metadata?.next_cursor || "";
        if (!cursor) break;
      }
      channels.sort((a, b) => Number(b.ext) - Number(a.ext) || a.name.localeCompare(b.name));
      cached = { at: Date.now(), team: me.team || "", url: me.url || "", channels };
    }
    return NextResponse.json({ configured: true, team: cached.team, url: cached.url, channels: cached.channels });
  } catch (e) {
    return NextResponse.json({ configured: true, error: (e as Error).message });
  }
}

import { type NextRequest, NextResponse } from "next/server";
import { timingSafeEqual } from "node:crypto";
import { staff } from "@/lib/inbox-m365";
import { recentSends, run } from "@/lib/reminders";

// GET: the daily run, called by Vercel Cron with "Authorization: Bearer <CRON_SECRET>".
// POST (office staff, from Settings → Reminders): {mode:"status"|"preview"|"digest"|"run"}.
export const maxDuration = 60;
const cronOk = (h: string | null) => {
  const want = process.env.CRON_SECRET ? `Bearer ${process.env.CRON_SECRET}` : "";
  if (!want || !h || h.length !== want.length) return false;
  return timingSafeEqual(Buffer.from(h), Buffer.from(want));
};
export async function GET(request: NextRequest) {
  if (!process.env.CRON_SECRET) return NextResponse.json({ message: "CRON_SECRET isn't set." }, { status: 503 });
  if (!cronOk(request.headers.get("authorization"))) return NextResponse.json({ message: "Not allowed." }, { status: 401 });
  try {
    const r = await run();
    console.info(`[reminders] ${r.today}: sent ${r.sent.length}${r.errors.length ? `, ${r.errors.length} failed: ${r.errors.join("; ")}` : ""}${r.skipped.length ? ` (${r.skipped.join("; ")})` : ""}`);
    return NextResponse.json({ ok: r.ok, today: r.today, sent: r.sent, skipped: r.skipped, errors: r.errors });
  } catch (e) {
    console.error("[reminders] failed:", (e as Error).message);
    return NextResponse.json({ message: (e as Error).message }, { status: 500 });
  }
}
export async function POST(request: NextRequest) {
  if (!(await staff())) return NextResponse.json({ message: "Not allowed." }, { status: 403 });
  const b = (await request.json().catch(() => ({}))) as { mode?: string };
  try {
    if (b.mode === "status") return NextResponse.json({ scheduled: !!process.env.CRON_SECRET, recent: await recentSends(30) });
    if (b.mode === "preview") {
      const r = await run({ dry: true });
      return NextResponse.json({ today: r.today, mailbox: r.mailbox, actions: r.actions.map(({ html, ...a }) => a) });
    }
    if (b.mode === "digest") return NextResponse.json(await run({ digestOnly: true }));
    if (b.mode === "run") return NextResponse.json(await run());
    return NextResponse.json({ message: "Unknown mode." }, { status: 400 });
  } catch (e) {
    return NextResponse.json({ message: (e as Error).message }, { status: 500 });
  }
}

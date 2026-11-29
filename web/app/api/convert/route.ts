import { type NextRequest, NextResponse } from "next/server";
import { getViewer } from "@/lib/supabase/server";

/**
 * /api/convert — scan-to-CAD jobs (see supabase/migrations/*_drawing_conversions.sql and worker/).
 *   POST { asset, fileName, page?, settings?, projectRef? } → queue a conversion of a PDF already
 *        uploaded to the assets bucket (SITREP uploads it with the bridge first). Returns { id }.
 *   GET  → the 20 most recent jobs.
 * Approved members only; the database's row-level security enforces the same rules.
 */

const COLS = "id,created_at,file_name,page,status,progress,started_at,finished_at,error,project_ref";

async function viewer() {
  const v = await getViewer();
  return v.userId && v.profile?.active ? v : null;
}

const asText = (v: unknown, max: number) => (typeof v === "string" ? v.trim().slice(0, max) : "");

/** Only the settings the worker understands, with sane sizes. */
function cleanSettings(raw: unknown) {
  const s = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const out: Record<string, unknown> = {};
  const scale = asText(s.scale, 40);
  if (scale) out.scale = scale;
  if (Array.isArray(s.tag_formats)) {
    const f = s.tag_formats.map((x) => asText(x, 60)).filter(Boolean).slice(0, 12);
    if (f.length) out.tag_formats = f;
  }
  // clean floor plan: which kinds of marks to remove, and the largest symbol size in feet
  if (s.clean && typeof s.clean === "object") {
    const c = s.clean as Record<string, unknown>;
    const clean: Record<string, unknown> = {};
    for (const k of ["text", "tags", "symbols", "leaders", "heavy", "border"]) clean[k] = c[k] === true;
    const ft = Number(c.symbol_max_ft);
    clean.symbol_max_ft = Number.isFinite(ft) ? Math.min(10, Math.max(0.5, ft)) : 3;
    if (Object.entries(clean).some(([k, v]) => k !== "symbol_max_ft" && v === true)) out.clean = clean;
  }
  return out;
}

export async function GET() {
  const v = await viewer();
  if (!v) return NextResponse.json({ message: "Sign in to see conversions." }, { status: 403 });
  const { data, error } = await v.supabase.from("conversions").select(COLS).order("created_at", { ascending: false }).limit(20);
  if (error) return NextResponse.json({ message: "Couldn't load conversions." }, { status: 500 });
  return NextResponse.json({ jobs: data ?? [] });
}

export async function POST(request: NextRequest) {
  const v = await viewer();
  if (!v) return NextResponse.json({ message: "Sign in to convert drawings." }, { status: 403 });
  let body: Record<string, unknown>;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ message: "Unreadable request." }, { status: 400 });
  }
  const asset = asText(body.asset, 200);
  if (!/^[A-Za-z0-9._-]{1,200}$/.test(asset)) return NextResponse.json({ message: "Upload the PDF first." }, { status: 400 });
  const fileName = asText(body.fileName, 200) || "drawing.pdf";
  const page = Math.max(0, Math.min(9999, Math.floor(Number(body.page) || 0)));
  const projectRef = asText(body.projectRef, 200) || null;

  const { data, error } = await v.supabase
    .from("conversions")
    .insert({ file_name: fileName, input_asset: asset, page, settings: cleanSettings(body.settings), project_ref: projectRef })
    .select("id")
    .single();
  if (error || !data) return NextResponse.json({ message: "Couldn't queue the conversion." }, { status: 500 });
  return NextResponse.json({ id: data.id });
}

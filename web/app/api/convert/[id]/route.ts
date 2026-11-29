import { type NextRequest, NextResponse } from "next/server";
import { getViewer } from "@/lib/supabase/server";

/**
 * /api/convert/<id>
 *   GET  → the job: status, progress and, when done, the result (asset ids of the DXF, plan
 *          image and lists, scale, and the device tags with their positions on the sheet).
 *   POST { action: "cancel" } → stop a job that hasn't finished.
 */

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

async function viewer() {
  const v = await getViewer();
  return v.userId && v.profile?.active ? v : null;
}

export async function GET(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const v = await viewer();
  if (!v) return NextResponse.json({ message: "Sign in to see conversions." }, { status: 403 });
  if (!UUID.test(id)) return NextResponse.json({ message: "Not found." }, { status: 404 });
  const { data, error } = await v.supabase
    .from("conversions")
    .select("id,created_at,file_name,input_asset,page,settings,status,progress,started_at,finished_at,result,error,project_ref")
    .eq("id", id)
    .maybeSingle();
  if (error) return NextResponse.json({ message: "Couldn't load the conversion." }, { status: 500 });
  if (!data) return NextResponse.json({ message: "Not found." }, { status: 404 });
  return NextResponse.json(data);
}

export async function POST(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const v = await viewer();
  if (!v) return NextResponse.json({ message: "Sign in to change conversions." }, { status: 403 });
  if (!UUID.test(id)) return NextResponse.json({ message: "Not found." }, { status: 404 });
  let body: { action?: string };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ message: "Unreadable request." }, { status: 400 });
  }
  if (body.action !== "cancel") return NextResponse.json({ message: "Unknown action." }, { status: 400 });
  const { data, error } = await v.supabase
    .from("conversions")
    .update({ status: "cancelled" })
    .eq("id", id)
    .in("status", ["queued", "running"])
    .select("id,status")
    .maybeSingle();
  if (error) return NextResponse.json({ message: "Couldn't cancel." }, { status: 500 });
  if (!data) return NextResponse.json({ message: "That conversion has already finished." }, { status: 409 });
  return NextResponse.json(data);
}

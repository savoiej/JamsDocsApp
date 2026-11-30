import { type NextRequest, NextResponse } from "next/server";
import { adminDb } from "@/lib/stripe-pay";
import { loadAsBuilt, registerCsv } from "@/lib/asbuilt";

// Downloads for the client's as-built page: the drawing set PDF (a five-minute signed link) or the equipment register as CSV.
export async function GET(request: NextRequest, { params }: { params: Promise<{ ref: string; file: string }> }) {
  const { ref, file } = await params;
  const a = await loadAsBuilt(ref).catch(() => null);
  if (!a) return NextResponse.json({ message: "This link isn't valid." }, { status: 404 });
  const base = `${a.client} - ${a.project} - as-built rev ${a.rev}`.replace(/[\\/:*?"<>|]+/g, " ").replace(/\s+/g, " ").trim();
  if (file === "register.csv")
    return new NextResponse(registerCsv(a.reg), { headers: { "content-type": "text/csv; charset=utf-8", "content-disposition": `attachment; filename="${base} - equipment.csv"`, "cache-control": "no-store" } });
  if (file === "drawings.pdf") {
    if (!a.pdf) return NextResponse.json({ message: "The PDF for this revision isn't ready yet." }, { status: 404 });
    const { data, error } = await adminDb().storage.from("assets").createSignedUrl(a.pdf.asset, 300, { download: `${base}.pdf` });
    if (error || !data?.signedUrl) return NextResponse.json({ message: "Couldn't open the PDF. Try again in a minute." }, { status: 502 });
    return NextResponse.redirect(data.signedUrl, 303);
  }
  return NextResponse.json({ message: "Not found." }, { status: 404 });
}

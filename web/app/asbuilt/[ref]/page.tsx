import type { Metadata } from "next";
import { loadAsBuilt } from "@/lib/asbuilt";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "As-built documentation · Jams Docs and Designs", robots: { index: false, follow: false } };
const day = (d?: string) => (d ? new Date(d.slice(0, 10) + "T12:00:00").toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric" }) : "");
function Brand({ firm, contact }: { firm: string; contact?: string }) {
  return (
    <header className="abtop">
      <div className="abtopin">
        <span className="abmark"><img src="/logo.png" alt="" width={40} height={40} /><b>{firm}</b></span>
        {contact && <span className="abcontact">{contact}</span>}
      </div>
    </header>
  );
}
const mb = (n: number) => (n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`);

export default async function AsBuiltPage({ params }: { params: Promise<{ ref: string }> }) {
  const { ref } = await params;
  const a = await loadAsBuilt(ref).catch(() => null);
  if (!a)
    return (
      <main className="abpage"><Brand firm="Jams Docs and Designs" /><div className="abwrap"><p className="abkick">As-built documentation</p><h1>This link isn’t valid</h1>
        <section className="abcard"><p style={{ margin: 0 }}>Please use the link from your most recent email, or ask us for a new one.</p></section></div></main>
    );
  const href = (f: string) => `/api/asbuilt/${encodeURIComponent(ref)}/${f}`;
  const rooms = [...new Set(a.reg.map((r) => r.loc || "").filter(Boolean))];
  return (
    <main className="abpage">
      <Brand firm={a.firm} contact={[a.firmPhone, a.firmEmail].filter(Boolean).join(" · ")} />
      <div className="abwrap">
        <p className="abkick">As-built documentation</p>
        <h1>{a.project || "As-built documentation"}</h1>
        <p className="abmeta">{[a.client, a.site, a.job && `Job ${a.job}`].filter(Boolean).join(" · ")}</p>
        <section className="abcard abcur">
          <div><span className="abrev">Rev {a.rev}</span><b>As-built drawing set</b><span className="abdim">Issued {day(a.at)} · {a.reg.length} devices{rooms.length ? ` in ${rooms.length} ${rooms.length === 1 ? "area" : "areas"}` : ""}</span></div>
          <div className="abdl">
            {a.pdf ? <a className="btn primary" href={href("drawings.pdf")}>Download drawings (PDF{a.pdf.size ? `, ${mb(a.pdf.size)}` : ""})</a> : <span className="abdim">The PDF is being prepared.</span>}
            {a.reg.length > 0 && <a className="btn" href={href("register.csv")}>Equipment list (CSV)</a>}
          </div>
        </section>
        {a.revs.length > 0 && (
          <section className="abcard"><h2>Revisions</h2>
            <table className="abt"><thead><tr><th>Rev</th><th>Issued</th><th>What changed</th><th>Approved by</th></tr></thead>
              <tbody>{a.revs.map((r) => (<tr key={r.rev + r.at}><td><b>{r.rev}</b></td><td>{day(r.at)}</td><td>{r.summary}</td><td>{r.approver}</td></tr>))}</tbody></table>
          </section>
        )}
        {a.reg.length > 0 && (
          <section className="abcard"><h2>Equipment</h2>
            <div className="abscroll"><table className="abt"><thead><tr><th>Tag</th><th>Equipment</th><th>Location</th><th>Serial</th><th>IP</th></tr></thead>
              <tbody>{a.reg.map((r, i) => (<tr key={i}><td className="mono">{r.tag}</td><td>{[r.mfr, r.model].filter(Boolean).join(" ")}<br /><span className="abdim">{r.desc}</span></td><td>{r.loc}</td><td className="mono">{r.serial}</td><td className="mono">{r.ip}</td></tr>))}</tbody></table></div>
          </section>
        )}
        <p className="abfoot">Prepared by {a.firm}.{a.firmEmail ? ` Questions or changes? Email ${a.firmEmail}` : ""}{a.firmPhone ? ` or call ${a.firmPhone}` : ""}{a.firmEmail || a.firmPhone ? "." : ""} This page always shows the latest issued revision.</p>
      </div>
    </main>
  );
}

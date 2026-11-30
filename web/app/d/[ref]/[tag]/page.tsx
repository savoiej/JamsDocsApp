import type { Metadata } from "next";
import { loadDevice } from "@/lib/devpage";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Equipment · Jams Docs and Designs", robots: { index: false, follow: false } };
const ERR: Record<string, string> = {
  problem: "Please describe what’s wrong.", contact: "Please leave an email address or a phone number so we can reach you.",
  busy: "We’ve received several requests in the last hour. Please call or email us instead.", link: "This label isn’t valid anymore. Please call or email us.",
  save: "Something went wrong sending your request. Please try again, or call us.", form: "Please try again.",
};
const when = (s: string) => { const d = new Date(s.length === 16 ? s + ":00" : s); return isNaN(+d) ? s : d.toLocaleString("en-US", { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }); };
function Brand({ firm, contact }: { firm: string; contact?: string }) {
  return (<header className="abtop"><div className="abtopin"><span className="abmark"><img src="/logo.png" alt="" width={40} height={40} /><b>{firm}</b></span>{contact && <span className="abcontact">{contact}</span>}</div></header>);
}
export default async function DevicePage({ params, searchParams }: { params: Promise<{ ref: string; tag: string }>; searchParams: Promise<{ sent?: string; err?: string }> }) {
  const { ref, tag } = await params, { sent, err } = await searchParams;
  const d = await loadDevice(ref, tag).catch(() => null);
  if (!d)
    return (<main className="abpage"><Brand firm="Jams Docs and Designs" /><div className="abwrap"><p className="abkick">Equipment</p><h1>This label isn’t valid</h1>
      <section className="abcard"><p style={{ margin: 0 }}>Please contact the company that installed this equipment.</p></section></div></main>);
  const contact = [d.phone, d.email].filter(Boolean).join(" · ");
  return (
    <main className="abpage">
      <Brand firm={d.firm} contact={contact} />
      <div className="abwrap abnarrow">
        <p className="abkick">Equipment · {d.dev.tag}</p>
        <h1>{[d.dev.mfr, d.dev.model].filter(Boolean).join(" ") || d.dev.tag}</h1>
        <p className="abmeta">{[d.dev.desc, d.dev.loc, d.client || d.site].filter(Boolean).join(" · ")}</p>
        {sent ? (
          <section className="abcard abcur"><div><b>Thanks, we’ve got it.</b><span className="abdim">Your request {sent !== "1" ? <b>{sent}</b> : null} is with {d.firm}. We’ll be in touch shortly{contact ? `. If it’s urgent, call ${d.phone || d.email}` : ""}.</span></div></section>
        ) : null}
        {(d.open.length > 0 || d.pending > 0) && (
          <section className="abcard"><h2>Open service requests</h2>
            {d.pending > 0 && <p className="abdim" style={{ margin: 0 }}>{d.pending} new {d.pending === 1 ? "request has" : "requests have"} been received and {d.pending === 1 ? "is" : "are"} being reviewed.</p>}
            {d.open.length > 0 && (<table className="abt"><tbody>{d.open.map((t) => (<tr key={t.id}><td className="mono">{t.id}</td><td>{t.issue}</td><td>{t.status}{t.when ? ` · ${when(t.when)}` : ""}</td></tr>))}</tbody></table>)}
          </section>
        )}
        {!sent && (
          <section className="abcard"><h2>Report a problem</h2>
            {err && ERR[err] && <div className="abmsg">{ERR[err]}</div>}
            <form method="post" action={`/api/d/${encodeURIComponent(ref)}/${encodeURIComponent(tag)}`} className="abform">
              <label>What’s wrong?<textarea name="problem" rows={4} required maxLength={2000} placeholder="e.g. The display won’t turn on, no sound from the ceiling speakers" /></label>
              <label>Your name<input name="name" maxLength={80} autoComplete="name" /></label>
              <label>Email or phone<input name="contact" required maxLength={120} autoComplete="email" placeholder="So we can reach you" /></label>
              <label className="abchk"><input type="checkbox" name="urgent" /> It’s urgent (a meeting or event is affected)</label>
              <input name="website" tabIndex={-1} autoComplete="off" className="abhp" aria-hidden="true" />
              <button className="btn primary" type="submit">Send to {d.firm}</button>
            </form>
          </section>
        )}
        <p className="abfoot">This equipment was documented and is supported by {d.firm}.{contact ? ` ${contact}.` : ""}</p>
      </div>
    </main>
  );
}

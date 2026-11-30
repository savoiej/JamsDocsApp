"use client";

import { useEffect, useRef, useState } from "react";
import type { Profile } from "@/lib/supabase/server";
import { createBridge } from "@/lib/jams-bridge";

declare global {
  interface Window {
    jamsBridge?: ReturnType<typeof createBridge>;
  }
}

/** SITREP runs in a frame; it reaches Supabase through window.jamsBridge, which stands in for the claude.ai runtime it was built on. */
const APPS = {
  netline: { name: "SITREP - Operations", src: "/api/jamsnet", ns: "", href: "/app", links: ["client"] },
  client: { name: "SITREP · Client App", src: "/api/client", ns: "client", href: "/client", links: ["netline"] },
} as const;
type AppKey = keyof typeof APPS;

export default function AppShell({ profile, app = "netline" }: { profile: Profile; app?: AppKey }) {
  const A = APPS[app];
  const [doc, setDoc] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  /* the Field app is a screen inside SITREP - Operations: switch to it in place, or open /app#field from the Client App */
  const openField = (e: React.MouseEvent) => {
    const w = frame.current?.contentWindow;
    if (app !== "netline" || !w) return;
    e.preventDefault();
    try { w.location.hash = "field"; } catch { window.location.href = "/app#field"; }
  };

  useEffect(() => {
    window.jamsBridge = createBridge(profile, { ns: A.ns });
    let alive = true;
    fetch(A.src, { cache: "no-store" })
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status));
        return r.text();
      })
      .then((html) => {
        if (!alive) return;
        const shim =
          "<script>try{Object.defineProperty(window,'claude',{value:{use:function(n){return parent.jamsBridge.use(n)}},configurable:true})}catch(e){window.claude={use:function(n){return parent.jamsBridge.use(n)}}}" +
          "try{if(parent.location.hash)history.replaceState(null,'',parent.location.hash)}catch(e){}</script>";
        setDoc(html.replace("<head>", "<head>" + shim));
      })
      .catch(() => alive && setError(`${A.name} couldn’t load. Reload the page to try again.`));
    return () => {
      alive = false;
    };
  }, [profile, A]);

  return (
    <div className="shell">
      <header className="shellbar">
        <b>{A.name}</b>
        {A.links.map((k) => (
          <a key={k} href={APPS[k].href}>
            {k === "netline" ? `Back to ${APPS[k].name}` : `Open ${APPS[k].name}`}
          </a>
        ))}
        <a href="/app#field" onClick={openField}>Open Field App</a>
        <span className="who">
          {profile.full_name || profile.email}
        </span>
        {profile.role === "admin" && <span className="tag">Admin</span>}
        {profile.role === "admin" && <a href="/admin/users">Team &amp; access</a>}
        <form action="/auth/signout" method="post">
          <button type="submit">Sign out</button>
        </form>
      </header>
      {error ? (
        <div className="loading" role="alert">{error}</div>
      ) : doc ? (
        <iframe ref={frame} className="appframe" title={A.name} srcDoc={doc} />
      ) : (
        <div className="loading">Opening {A.name}…</div>
      )}
    </div>
  );
}

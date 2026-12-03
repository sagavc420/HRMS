import React, { useEffect, useState } from 'react';
import { API_BASE } from '../lib/apiBase';
import { Loader2, Building2, ArrowRight, ShieldCheck } from 'lucide-react';

/**
 * Public landing page / tenant directory. Lists every workspace the platform
 * owner marked "show publicly"; clicking one opens that tenant's workspace at
 * /{slug}. This is the main page of the whole system.
 */
export default function TenantDirectory() {
  const [tenants, setTenants] = useState([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    document.title = 'VidyaHR · Workspaces';
    (async () => {
      try {
        const res = await fetch(`${API_BASE}/api/public/tenants`);
        const data = await res.json();
        setTenants(Array.isArray(data) ? data : []);
      } catch { /* ignore */ }
      finally { setLoading(false); }
    })();
  }, []);

  return (
    <div className="min-h-screen bg-slate-950 text-white" data-testid="tenant-directory">
      <div className="max-w-5xl mx-auto px-6 py-16">
        <div className="flex items-center gap-3 mb-14">
          <div className="h-11 w-11 rounded-xl bg-indigo-500 flex items-center justify-center">
            <ShieldCheck className="h-6 w-6" />
          </div>
          <div>
            <div className="text-xl font-semibold tracking-tight">VidyaHR</div>
            <div className="text-xs text-slate-400">Human Resource Management · Workspaces</div>
          </div>
        </div>

        <h1 className="text-3xl sm:text-4xl font-bold tracking-tight mb-2">Choose your workspace</h1>
        <p className="text-slate-400 mb-10">Select an organisation to sign in.</p>

        {loading ? (
          <div className="flex justify-center py-20"><Loader2 className="h-6 w-6 animate-spin text-slate-500" /></div>
        ) : tenants.length === 0 ? (
          <div className="text-slate-500 py-20 text-center">No workspaces are published yet.</div>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {tenants.map((t) => (
              <a key={t.slug} href={`/${t.slug}`} data-testid={`directory-tenant-${t.slug}`}
                className="group rounded-2xl border border-slate-800 bg-slate-900 p-6 hover:border-indigo-500 hover:bg-slate-800/60 transition-colors">
                <div className="flex items-center gap-4">
                  <div className="h-12 w-12 rounded-xl flex items-center justify-center text-white overflow-hidden shrink-0"
                    style={{ backgroundColor: t.branding?.primary_color || '#1e3a8a' }}>
                    {t.branding?.logo_url
                      ? <img src={t.branding.logo_url} alt="" className="h-12 w-12 object-cover" />
                      : <Building2 className="h-6 w-6" />}
                  </div>
                  <div className="min-w-0">
                    <div className="font-semibold leading-tight truncate">{t.name}</div>
                    <div className="text-xs text-slate-400 truncate">{t.landing?.tagline || `/${t.slug}`}</div>
                  </div>
                </div>
                <div className="mt-5 flex items-center justify-between text-sm text-indigo-400">
                  <span className="font-mono text-xs text-slate-500">/{t.slug}</span>
                  <span className="inline-flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                    Open <ArrowRight className="h-4 w-4" />
                  </span>
                </div>
              </a>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

import React, { useEffect, useState } from 'react';
import { API_BASE } from '../lib/apiBase';
import { TenantContext } from '../context/TenantContext';
import { Loader2, Building2, ArrowLeft } from 'lucide-react';

/**
 * Validates the tenant slug from the URL against the control plane before the
 * HRMS app renders. An unknown slug shows a clean "workspace not found" page
 * (and the backend separately binds a void DB, so it can never reach SGI).
 */
export default function TenantGate({ slug, children }) {
  const [state, setState] = useState('loading'); // loading | ok | notfound
  const [tenant, setTenant] = useState(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await fetch(`${API_BASE}/api/public/tenants/${slug}`);
        if (!res.ok) { if (alive) setState('notfound'); return; }
        const data = await res.json();
        if (!alive) return;
        setTenant(data);
        setState('ok');
        if (data?.branding?.primary_color) {
          document.documentElement.style.setProperty('--tenant-primary', data.branding.primary_color);
        }
        if (data?.name) document.title = `${data.name} · HRMS`;
      } catch {
        if (alive) setState('notfound');
      }
    })();
    return () => { alive = false; };
  }, [slug]);

  if (state === 'loading') {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50" data-testid="tenant-gate-loading">
        <Loader2 className="h-6 w-6 animate-spin text-slate-400" />
      </div>
    );
  }

  if (state === 'notfound') {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 p-6" data-testid="tenant-not-found">
        <div className="text-center max-w-sm">
          <div className="h-14 w-14 rounded-2xl bg-slate-200 flex items-center justify-center mx-auto mb-4">
            <Building2 className="h-7 w-7 text-slate-500" />
          </div>
          <h1 className="text-xl font-semibold text-slate-900">Workspace not found</h1>
          <p className="text-sm text-slate-500 mt-1">
            There is no workspace at <span className="font-mono">/{slug}</span>.
          </p>
          <a href="/" className="inline-flex items-center gap-1.5 mt-5 text-sm font-medium text-indigo-600 hover:underline" data-testid="back-to-directory">
            <ArrowLeft className="h-4 w-4" /> Back to all workspaces
          </a>
        </div>
      </div>
    );
  }

  return <TenantContext.Provider value={tenant}>{children}</TenantContext.Provider>;
}

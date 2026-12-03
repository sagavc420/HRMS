import React, { useEffect, useState, useCallback } from 'react';
import { getApiBase } from '../lib/apiBase';
import { Card } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Badge } from '../components/ui/badge';
import { Switch } from '../components/ui/switch';
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter, DialogDescription,
} from '../components/ui/dialog';
import { toast } from 'sonner';
import {
  Building2, Plus, Power, PauseCircle, PlayCircle, Trash2, Pencil, ExternalLink,
  LogOut, Loader2, Copy, ShieldCheck,
} from 'lucide-react';

const TOKEN_KEY = 'vidyahr-platform-token';
const API = getApiBase();

const STATUS_STYLE = {
  active: 'bg-emerald-100 text-emerald-700 border-emerald-200',
  suspended: 'bg-red-100 text-red-700 border-red-200',
  paused: 'bg-amber-100 text-amber-700 border-amber-200',
};

const emptyForm = {
  name: '', slug: '', admin_email: '', admin_password: '',
  show_public: true, primary_color: '#1e3a8a', logo_url: '', tagline: '',
  website: '', contact_email: '', about: '',
};

export default function PlatformConsole() {
  const [token, setToken] = useState(() => localStorage.getItem(TOKEN_KEY) || '');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [tenants, setTenants] = useState([]);
  const [loading, setLoading] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editing, setEditing] = useState(null); // tenant_id or null (create)
  const [form, setForm] = useState(emptyForm);
  const [createdCred, setCreatedCred] = useState(null);

  const authHeaders = useCallback(() => ({
    'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json',
  }), [token]);

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    try {
      const res = await fetch(`${API}/api/platform/tenants`, { headers: authHeaders() });
      if (res.status === 401) { localStorage.removeItem(TOKEN_KEY); setToken(''); return; }
      const data = await res.json();
      setTenants(Array.isArray(data) ? data : []);
    } catch (e) { toast.error('Could not load tenants'); }
    finally { setLoading(false); }
  }, [token, authHeaders]);

  useEffect(() => { load(); }, [load]);

  const doLogin = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      const res = await fetch(`${API}/api/platform/login`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      });
      const data = await res.json();
      if (!res.ok) { toast.error(data.detail || 'Login failed'); return; }
      localStorage.setItem(TOKEN_KEY, data.access_token);
      setToken(data.access_token);
      toast.success('Welcome back');
    } catch (e) { toast.error('Login failed'); }
    finally { setBusy(false); }
  };

  const logout = () => { localStorage.removeItem(TOKEN_KEY); setToken(''); };

  const openCreate = () => { setEditing(null); setForm(emptyForm); setCreatedCred(null); setDialogOpen(true); };
  const openEdit = (t) => {
    setEditing(t.tenant_id);
    setForm({
      name: t.name || '', slug: t.slug || '', admin_email: t.admin_email || '', admin_password: '',
      show_public: !!t.show_public,
      primary_color: t.branding?.primary_color || '#1e3a8a',
      logo_url: t.branding?.logo_url || '',
      tagline: t.landing?.tagline || '', about: t.landing?.about || '',
      website: t.contact?.website || '', contact_email: t.contact?.email || '',
    });
    setCreatedCred(null);
    setDialogOpen(true);
  };

  const save = async () => {
    setBusy(true);
    try {
      const branding = { primary_color: form.primary_color, logo_url: form.logo_url };
      const landing = { tagline: form.tagline, about: form.about };
      const contact = { website: form.website, email: form.contact_email };
      if (editing) {
        const res = await fetch(`${API}/api/platform/tenants/${editing}`, {
          method: 'PUT', headers: authHeaders(),
          body: JSON.stringify({ name: form.name, show_public: form.show_public, branding, landing, contact }),
        });
        const data = await res.json();
        if (!res.ok) { toast.error(data.detail || 'Update failed'); return; }
        toast.success('Tenant updated');
        setDialogOpen(false);
      } else {
        const res = await fetch(`${API}/api/platform/tenants`, {
          method: 'POST', headers: authHeaders(),
          body: JSON.stringify({
            name: form.name, slug: form.slug, admin_email: form.admin_email,
            admin_password: form.admin_password || undefined,
            show_public: form.show_public, branding, landing, contact,
          }),
        });
        const data = await res.json();
        if (!res.ok) { toast.error(data.detail || 'Create failed'); return; }
        toast.success('Tenant created');
        setCreatedCred({ email: data.admin_email, password: data.admin_password, slug: data.slug });
      }
      load();
    } catch (e) { toast.error('Save failed'); }
    finally { setBusy(false); }
  };

  const setStatus = async (t, status) => {
    if (status === 'suspended' && !window.confirm(`Suspend "${t.name}"? Its users will be blocked from logging in.`)) return;
    try {
      const res = await fetch(`${API}/api/platform/tenants/${t.tenant_id}/status`, {
        method: 'PUT', headers: authHeaders(), body: JSON.stringify({ status }),
      });
      const data = await res.json();
      if (!res.ok) { toast.error(data.detail || 'Failed'); return; }
      toast.success(`Set to ${status}`);
      load();
    } catch (e) { toast.error('Failed'); }
  };

  const remove = async (t) => {
    if (!window.confirm(`Delete "${t.name}"? Their data is kept and hidden (recoverable).`)) return;
    try {
      const res = await fetch(`${API}/api/platform/tenants/${t.tenant_id}`, {
        method: 'DELETE', headers: authHeaders(),
      });
      const data = await res.json();
      if (!res.ok) { toast.error(data.detail || 'Failed'); return; }
      toast.success('Tenant deleted (recoverable)');
      load();
    } catch (e) { toast.error('Failed'); }
  };

  // ---------- Login screen ----------
  if (!token) {
    return (
      <div className="min-h-screen bg-slate-950 flex items-center justify-center p-6" data-testid="platform-login-screen">
        <div className="w-full max-w-md">
          <div className="flex items-center gap-3 mb-8 text-white">
            <div className="h-11 w-11 rounded-xl bg-indigo-500 flex items-center justify-center">
              <ShieldCheck className="h-6 w-6" />
            </div>
            <div>
              <div className="text-xl font-semibold tracking-tight">VidyaHR</div>
              <div className="text-xs text-slate-400">Platform Console</div>
            </div>
          </div>
          <Card className="p-7 bg-slate-900 border-slate-800">
            <h1 className="text-lg font-semibold text-white mb-1">Pro Super Admin sign in</h1>
            <p className="text-sm text-slate-400 mb-6">Manage every tenant workspace.</p>
            <form onSubmit={doLogin} className="space-y-4">
              <div>
                <Label className="text-slate-300">Email</Label>
                <Input value={email} onChange={(e) => setEmail(e.target.value)} type="email" required
                  className="bg-slate-800 border-slate-700 text-white" data-testid="platform-email" />
              </div>
              <div>
                <Label className="text-slate-300">Password</Label>
                <Input value={password} onChange={(e) => setPassword(e.target.value)} type="password" required
                  className="bg-slate-800 border-slate-700 text-white" data-testid="platform-password" />
              </div>
              <Button type="submit" disabled={busy} className="w-full bg-indigo-500 hover:bg-indigo-600" data-testid="platform-login-btn">
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : 'Sign in'}
              </Button>
            </form>
          </Card>
        </div>
      </div>
    );
  }

  // ---------- Console ----------
  return (
    <div className="min-h-screen bg-slate-50" data-testid="platform-console">
      <header className="bg-slate-950 text-white">
        <div className="max-w-6xl mx-auto px-6 py-4 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="h-9 w-9 rounded-lg bg-indigo-500 flex items-center justify-center">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <div className="font-semibold tracking-tight">VidyaHR Platform</div>
              <div className="text-xs text-slate-400">Tenant management</div>
            </div>
          </div>
          <Button variant="ghost" onClick={logout} className="text-slate-300 hover:text-white hover:bg-slate-800" data-testid="platform-logout">
            <LogOut className="h-4 w-4 mr-1.5" /> Sign out
          </Button>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-6 py-8">
        <div className="flex items-center justify-between mb-6">
          <div>
            <h1 className="text-2xl font-bold text-slate-900">Tenants</h1>
            <p className="text-sm text-slate-500">{tenants.length} workspace(s)</p>
          </div>
          <Button onClick={openCreate} className="bg-indigo-600 hover:bg-indigo-700" data-testid="create-tenant-btn">
            <Plus className="h-4 w-4 mr-1.5" /> New tenant
          </Button>
        </div>

        {loading ? (
          <div className="flex justify-center py-16"><Loader2 className="h-6 w-6 animate-spin text-slate-400" /></div>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {tenants.map((t) => (
              <Card key={t.tenant_id} className="p-5 flex flex-col" data-testid={`tenant-card-${t.slug}`}>
                <div className="flex items-start justify-between">
                  <div className="flex items-center gap-3">
                    <div className="h-10 w-10 rounded-lg flex items-center justify-center text-white"
                      style={{ backgroundColor: t.branding?.primary_color || '#1e3a8a' }}>
                      {t.branding?.logo_url
                        ? <img src={t.branding.logo_url} alt="" className="h-10 w-10 rounded-lg object-cover" />
                        : <Building2 className="h-5 w-5" />}
                    </div>
                    <div>
                      <div className="font-semibold text-slate-900 leading-tight">{t.name}</div>
                      <div className="text-xs text-slate-400">/{t.slug}</div>
                    </div>
                  </div>
                  <Badge className={`border ${STATUS_STYLE[t.status] || ''}`} data-testid={`tenant-status-${t.slug}`}>{t.status}</Badge>
                </div>

                <div className="mt-4 text-xs text-slate-500 space-y-1 flex-1">
                  <div>Admin: {t.admin_email || '—'}</div>
                  <div className="flex items-center gap-1">
                    {t.show_public ? 'Listed on public page' : 'Hidden from public page'}
                    {t.is_primary && <span className="ml-1 text-indigo-600 font-medium">· Primary</span>}
                  </div>
                </div>

                <div className="mt-4 flex flex-wrap gap-1.5">
                  <Button size="sm" variant="outline" onClick={() => openEdit(t)} data-testid={`edit-tenant-${t.slug}`}>
                    <Pencil className="h-3.5 w-3.5 mr-1" /> Edit
                  </Button>
                  <a href={`/${t.slug}`} target="_blank" rel="noreferrer">
                    <Button size="sm" variant="outline" data-testid={`open-tenant-${t.slug}`}>
                      <ExternalLink className="h-3.5 w-3.5 mr-1" /> Open
                    </Button>
                  </a>
                  {!t.is_primary && (
                    <>
                      {t.status === 'active' ? (
                        <>
                          <Button size="sm" variant="outline" className="text-amber-600" onClick={() => setStatus(t, 'paused')} data-testid={`pause-tenant-${t.slug}`}>
                            <PauseCircle className="h-3.5 w-3.5 mr-1" /> Pause
                          </Button>
                          <Button size="sm" variant="outline" className="text-red-600" onClick={() => setStatus(t, 'suspended')} data-testid={`suspend-tenant-${t.slug}`}>
                            <Power className="h-3.5 w-3.5 mr-1" /> Suspend
                          </Button>
                        </>
                      ) : (
                        <Button size="sm" variant="outline" className="text-emerald-600" onClick={() => setStatus(t, 'active')} data-testid={`activate-tenant-${t.slug}`}>
                          <PlayCircle className="h-3.5 w-3.5 mr-1" /> Activate
                        </Button>
                      )}
                      <Button size="sm" variant="outline" className="text-red-600" onClick={() => remove(t)} data-testid={`delete-tenant-${t.slug}`}>
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </>
                  )}
                </div>
              </Card>
            ))}
          </div>
        )}
      </main>

      {/* Create / Edit dialog */}
      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-lg max-h-[88dvh] overflow-y-auto" data-testid="tenant-dialog">
          <DialogHeader>
            <DialogTitle>{editing ? 'Edit tenant' : 'New tenant'}</DialogTitle>
            <DialogDescription>
              {editing ? 'Update this workspace’s info and branding.' : 'Creates a fresh, blank HRMS with its own Super Admin.'}
            </DialogDescription>
          </DialogHeader>

          {createdCred ? (
            <div className="space-y-3">
              <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-4 text-sm">
                <div className="font-medium text-emerald-800 mb-2">Tenant created. Share these one-time credentials:</div>
                <div className="font-mono text-xs break-all text-slate-700">Email: {createdCred.email}</div>
                <div className="font-mono text-xs break-all text-slate-700">Password: {createdCred.password}</div>
                <Button size="sm" variant="outline" className="mt-2"
                  onClick={() => { navigator.clipboard.writeText(`Email: ${createdCred.email}\nPassword: ${createdCred.password}`); toast.success('Copied'); }}>
                  <Copy className="h-3.5 w-3.5 mr-1" /> Copy
                </Button>
              </div>
              <Button className="w-full" onClick={() => setDialogOpen(false)}>Done</Button>
            </div>
          ) : (
            <div className="space-y-4">
              <div>
                <Label>Name</Label>
                <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Acme College" data-testid="tenant-name" />
              </div>
              {!editing && (
                <>
                  <div>
                    <Label>Web address (slug)</Label>
                    <Input value={form.slug} onChange={(e) => setForm({ ...form, slug: e.target.value.toLowerCase() })} placeholder="acme" data-testid="tenant-slug" />
                    <p className="text-xs text-slate-400 mt-1">Opens at yoursite.com/<b>{form.slug || 'slug'}</b></p>
                  </div>
                  <div>
                    <Label>Tenant admin email</Label>
                    <Input value={form.admin_email} onChange={(e) => setForm({ ...form, admin_email: e.target.value })} type="email" placeholder="admin@acme.edu" data-testid="tenant-admin-email" />
                  </div>
                  <div>
                    <Label>Admin password (optional)</Label>
                    <Input value={form.admin_password} onChange={(e) => setForm({ ...form, admin_password: e.target.value })} placeholder="Leave blank to auto-generate" data-testid="tenant-admin-password" />
                  </div>
                </>
              )}
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <Label>Brand colour</Label>
                  <div className="flex gap-2 items-center">
                    <input type="color" value={form.primary_color} onChange={(e) => setForm({ ...form, primary_color: e.target.value })} className="h-9 w-12 rounded border" data-testid="tenant-color" />
                    <Input value={form.primary_color} onChange={(e) => setForm({ ...form, primary_color: e.target.value })} />
                  </div>
                </div>
                <div>
                  <Label>Logo URL</Label>
                  <Input value={form.logo_url} onChange={(e) => setForm({ ...form, logo_url: e.target.value })} placeholder="https://…" data-testid="tenant-logo" />
                </div>
              </div>
              <div>
                <Label>Tagline (for landing)</Label>
                <Input value={form.tagline} onChange={(e) => setForm({ ...form, tagline: e.target.value })} placeholder="Human Resource Management" data-testid="tenant-tagline" />
              </div>
              <div className="flex items-center justify-between rounded-lg border p-3">
                <div>
                  <div className="text-sm font-medium">Show on public landing page</div>
                  <div className="text-xs text-slate-400">Visible as a card anyone can click</div>
                </div>
                <Switch checked={form.show_public} onCheckedChange={(v) => setForm({ ...form, show_public: v })} data-testid="tenant-show-public" />
              </div>
            </div>
          )}

          {!createdCred && (
            <DialogFooter>
              <Button variant="outline" onClick={() => setDialogOpen(false)}>Cancel</Button>
              <Button onClick={save} disabled={busy} className="bg-indigo-600 hover:bg-indigo-700" data-testid="save-tenant-btn">
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : (editing ? 'Save changes' : 'Create tenant')}
              </Button>
            </DialogFooter>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}

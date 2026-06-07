import React, { useCallback, useEffect, useState } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Badge } from '../components/ui/badge';
import { Checkbox } from '../components/ui/checkbox';
import { Switch } from '../components/ui/switch';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue
} from '../components/ui/select';
import {
  UserPlus, KeyRound, Loader2, Copy, ShieldCheck, RefreshCw, CheckCheck, X
} from 'lucide-react';
import { toast } from 'sonner';
import { API_BASE as API } from '../lib/apiBase';

const headers = () => {
  const t = localStorage.getItem('hrms-token');
  return t ? { Authorization: `Bearer ${t}` } : {};
};
const jheaders = () => ({ 'Content-Type': 'application/json', ...headers() });

// Permissions grouped by module so the form is scannable
const MODULES = [
  { key: 'users', title: 'Users & Roles', perms: ['users.view', 'users.add', 'users.edit', 'users.delete', 'users.approve', 'roles.view', 'roles.add', 'roles.edit', 'roles.delete', 'roles.assign'] },
  { key: 'entities', title: 'Entities / Institutes', perms: ['entities.view', 'entities.add', 'entities.edit', 'entities.delete'] },
  { key: 'branches', title: 'Branches / Multi-City', perms: ['branches.view', 'branches.manage'] },
  { key: 'employees', title: 'Employees', perms: ['employees.view', 'employees.add', 'employees.edit', 'employees.delete', 'employees.view_salary', 'employees.edit_salary'] },
  { key: 'attendance', title: 'Attendance', perms: ['attendance.view', 'attendance.mark', 'attendance.edit', 'attendance.bulk_mark'] },
  { key: 'leaves', title: 'Leaves', perms: ['leaves.view', 'leaves.apply', 'leaves.approve_l1', 'leaves.approve_l2', 'leaves.approve_l3', 'leaves.reject', 'leaves.view_all'] },
  { key: 'leave_policy', title: 'Leave Policies', perms: ['leave_policy.view', 'leave_policy.edit'] },
  { key: 'payroll', title: 'Payroll', perms: ['payroll.view', 'payroll.generate', 'payroll.approve', 'payroll.view_all'] },
  { key: 'salary_revision', title: 'Salary Revisions', perms: ['salary_revision.view', 'salary_revision.add', 'salary_revision.approve'] },
  { key: 'recruitment', title: 'Recruitment / ATS', perms: ['recruitment.view', 'recruitment.add', 'recruitment.edit', 'recruitment.delete', 'recruitment.score', 'recruitment.approve', 'recruitment.hire'] },
  { key: 'performance', title: 'Performance Reviews', perms: ['performance.view', 'performance.add', 'performance.edit', 'performance.delete', 'performance.review'] },
  { key: 'lnd', title: 'Learning & Development', perms: ['lnd.view', 'lnd.add', 'lnd.edit', 'lnd.delete', 'lnd.enroll'] },
  { key: 'documents', title: 'Documents', perms: ['documents.view', 'documents.add', 'documents.edit', 'documents.delete', 'documents.view_all'] },
  { key: 'notices', title: 'Notices', perms: ['notices.view', 'notices.add', 'notices.edit', 'notices.delete'] },
  { key: 'reports', title: 'Reports & Analytics', perms: ['reports.view', 'reports.export', 'reports.compliance', 'ai_report.view'] },
  { key: 'audit', title: 'Audit Trail', perms: ['audit.view', 'audit.export'] },
  { key: 'data_integrity', title: 'Data Integrity', perms: ['data_integrity.view', 'data_integrity.repair'] },
  { key: 'settings', title: 'Settings', perms: ['settings.view', 'settings.edit', 'settings.system'] },
];

// Quick role presets — pre-checks a sensible set of permissions for the chosen role
const ROLE_PRESETS = {
  employee:       ['attendance.view', 'leaves.view', 'leaves.apply', 'payroll.view', 'documents.view', 'notices.view', 'lnd.view', 'settings.view'],
  hod:            ['employees.view', 'attendance.view', 'attendance.mark', 'leaves.view', 'leaves.apply', 'leaves.approve_l1', 'leaves.view_all', 'payroll.view', 'recruitment.view', 'recruitment.score', 'performance.view', 'performance.review', 'reports.view', 'documents.view', 'notices.view', 'notices.add', 'lnd.view', 'lnd.enroll', 'settings.view'],
  principal:      ['users.view', 'employees.view', 'attendance.view', 'leaves.view', 'leaves.apply', 'leaves.approve_l2', 'leaves.view_all', 'payroll.view', 'payroll.view_all', 'recruitment.view', 'performance.view', 'performance.review', 'reports.view', 'reports.export', 'documents.view', 'documents.view_all', 'notices.view', 'notices.add', 'notices.edit', 'lnd.view', 'lnd.edit', 'settings.view'],
  director:       ['users.view', 'employees.view', 'attendance.view', 'leaves.view', 'leaves.apply', 'leaves.approve_l2', 'leaves.approve_l3', 'leaves.view_all', 'payroll.view', 'payroll.view_all', 'recruitment.view', 'recruitment.approve', 'performance.view', 'performance.review', 'reports.view', 'reports.export', 'ai_report.view', 'documents.view_all', 'notices.view', 'notices.add', 'notices.edit', 'lnd.view', 'audit.view', 'settings.view'],
  hr:             ['users.view', 'users.add', 'users.edit', 'users.approve', 'roles.view', 'employees.view', 'employees.add', 'employees.edit', 'employees.view_salary', 'employees.edit_salary', 'attendance.view', 'attendance.mark', 'attendance.edit', 'attendance.bulk_mark', 'leaves.view', 'leaves.apply', 'leaves.approve_l3', 'leaves.reject', 'leaves.view_all', 'leave_policy.view', 'leave_policy.edit', 'payroll.view', 'payroll.generate', 'payroll.view_all', 'salary_revision.view', 'salary_revision.add', 'recruitment.view', 'recruitment.add', 'recruitment.edit', 'recruitment.hire', 'performance.view', 'performance.add', 'performance.edit', 'reports.view', 'reports.export', 'reports.compliance', 'documents.view_all', 'documents.add', 'documents.edit', 'notices.view', 'notices.add', 'notices.edit', 'lnd.view', 'lnd.add', 'lnd.edit', 'settings.view', 'settings.edit'],
  finance:        ['employees.view', 'employees.view_salary', 'payroll.view', 'payroll.generate', 'payroll.approve', 'payroll.view_all', 'salary_revision.view', 'salary_revision.add', 'salary_revision.approve', 'reports.view', 'reports.export', 'settings.view'],
  branch_admin:   ['users.view', 'employees.view', 'employees.add', 'employees.edit', 'employees.view_salary', 'attendance.view', 'attendance.mark', 'attendance.edit', 'attendance.bulk_mark', 'leaves.view', 'leaves.apply', 'leaves.approve_l1', 'leaves.view_all', 'payroll.view', 'payroll.view_all', 'recruitment.view', 'performance.view', 'reports.view', 'reports.export', 'documents.view_all', 'notices.view', 'notices.add', 'lnd.view', 'branches.view', 'settings.view'],
  admin:          ['users.view', 'users.add', 'users.edit', 'users.approve', 'roles.view', 'roles.assign', 'employees.view', 'employees.add', 'employees.edit', 'employees.delete', 'employees.view_salary', 'employees.edit_salary', 'attendance.view', 'attendance.mark', 'attendance.edit', 'attendance.bulk_mark', 'leaves.view', 'leaves.apply', 'leaves.approve_l1', 'leaves.approve_l2', 'leaves.approve_l3', 'leaves.reject', 'leaves.view_all', 'leave_policy.view', 'leave_policy.edit', 'payroll.view', 'payroll.generate', 'payroll.approve', 'payroll.view_all', 'salary_revision.view', 'salary_revision.add', 'salary_revision.approve', 'recruitment.view', 'recruitment.add', 'recruitment.edit', 'recruitment.delete', 'recruitment.score', 'recruitment.approve', 'recruitment.hire', 'performance.view', 'performance.add', 'performance.edit', 'performance.delete', 'performance.review', 'lnd.view', 'lnd.add', 'lnd.edit', 'lnd.delete', 'lnd.enroll', 'documents.view_all', 'documents.add', 'documents.edit', 'documents.delete', 'notices.view', 'notices.add', 'notices.edit', 'notices.delete', 'reports.view', 'reports.export', 'reports.compliance', 'ai_report.view', 'audit.view', 'audit.export', 'data_integrity.view', 'data_integrity.repair', 'branches.view', 'branches.manage', 'settings.view', 'settings.edit'],
};

const ROLE_OPTIONS = [
  { value: 'employee',     label: 'Employee — basic self-service' },
  { value: 'hod',          label: 'HOD — head of department' },
  { value: 'principal',    label: 'Principal' },
  { value: 'director',     label: 'Director' },
  { value: 'hr',           label: 'HR — employee + leave + payroll' },
  { value: 'finance',      label: 'Finance — payroll only' },
  { value: 'branch_admin', label: 'Institute / Branch Admin' },
  { value: 'admin',        label: 'Admin (entity)' },
  { value: '__custom__',   label: '+ Custom role… (e.g. Chairman, Trustee, Auditor)' },
];

// Read-only view preset (Dashboard + Employees + Attendance + Leaves + Payroll + Reports + Branches + Performance + Recruitment + Notices)
const VIEW_ONLY_PRESET = [
  'employees.view', 'employees.view_salary',
  'attendance.view',
  'leaves.view', 'leaves.view_all',
  'payroll.view', 'payroll.view_all',
  'reports.view', 'reports.export', 'ai_report.view',
  'branches.view',
  'performance.view',
  'recruitment.view',
  'documents.view_all',
  'notices.view',
  'lnd.view',
  'audit.view',
  'settings.view',
];

function genPassword() {
  const alpha = 'abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  let pw = 'Temp@';
  for (let i = 0; i < 8; i++) pw += alpha[Math.floor(Math.random() * alpha.length)];
  return pw;
}

export default function CreateUser() {
  const [entities, setEntities] = useState([]);
  const [meta, setMeta] = useState({ departments: [], designations: [] });
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState(null);

  const [form, setForm] = useState({
    name: '', email: '', phone: '',
    role: 'employee', custom_role: '', cross_entity: false,
    entity_id: '', department: '', designation: '',
    category: 'Teaching', appointment_type: 'Permanent',
    password: genPassword(),
    permissions: [...ROLE_PRESETS.employee],
  });

  const fetchMeta = useCallback(async () => {
    try {
      const [eRes, mRes] = await Promise.all([
        fetch(`${API}/api/entities`, { headers: headers() }),
        fetch(`${API}/api/admin/master-directory/meta`, { headers: headers() }),
      ]);
      if (eRes.ok) {
        const list = await eRes.json();
        // Sort by level + name
        list.sort((a, b) => ((a.level || 0) - (b.level || 0)) || (a.name || '').localeCompare(b.name || ''));
        setEntities(list);
      }
      if (mRes.ok) setMeta(await mRes.json());
    } catch (e) { /* ignore */ }
  }, []);
  useEffect(() => { fetchMeta(); }, [fetchMeta]);

  const togglePerm = (code) => {
    const has = form.permissions.includes(code);
    const next = has ? form.permissions.filter((p) => p !== code) : [...form.permissions, code];
    setForm({ ...form, permissions: next });
  };

  const toggleModule = (perms, on) => {
    const base = form.permissions.filter((p) => !perms.includes(p));
    const next = on ? [...base, ...perms] : base;
    setForm({ ...form, permissions: next });
  };

  const validate = () => {
    if (!form.name.trim()) return 'Name is required';
    if (!form.email.trim() || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email)) return 'Valid email is required';
    if (!form.password || form.password.length < 6) return 'Password must be at least 6 characters';
    if (!form.role) return 'Role is required';
    if (form.role === '__custom__' && !form.custom_role.trim()) return 'Custom role name is required';
    return null;
  };

  const submit = async () => {
    const err = validate();
    if (err) { toast.error(err); return; }
    setSubmitting(true);
    try {
      const effectiveRole = form.role === '__custom__'
        ? form.custom_role.trim().toLowerCase().replace(/\s+/g, '_')
        : form.role;
      const payload = {
        name: form.name.trim(),
        email: form.email.trim().toLowerCase(),
        password: form.password,
        role: effectiveRole,
        // When Cross-Institute is on, force entity_id null so role-scoping guards skip the entity filter
        entity_id: form.cross_entity ? undefined : (form.entity_id || undefined),
        department: form.department || undefined,
        designation: form.designation || undefined,
        category: form.category || undefined,
        appointment_type: form.appointment_type || undefined,
        custom_permissions: [...form.permissions],
        // Don't create an Employee record for cross-org viewers (Chairman/Trustee/Auditor) — they're not staff
        create_employee_record: !form.cross_entity,
      };
      const res = await fetch(`${API}/api/admin/create-user`, {
        method: 'POST', headers: jheaders(), body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Create failed');
      setResult({ ...data, email: payload.email, password: form.password, role: effectiveRole, cross_entity: form.cross_entity });
      toast.success('User created successfully');
    } catch (e) {
      toast.error(e.message || 'Create failed');
    } finally {
      setSubmitting(false);
    }
  };

  const resetForm = () => {
    setResult(null);
    setForm({
      name: '', email: '', phone: '',
      role: 'employee', custom_role: '', cross_entity: false,
      entity_id: '', department: '', designation: '',
      category: 'Teaching', appointment_type: 'Permanent',
      password: genPassword(),
      permissions: [...ROLE_PRESETS.employee],
    });
  };

  const copyCreds = () => {
    if (!result) return;
    const txt = `Login: ${window.location.origin}/login\nEmail: ${result.email}\nPassword: ${result.password}`;
    navigator.clipboard?.writeText(txt);
    toast.success('Credentials copied');
  };

  return (
    <div className="space-y-4" data-testid="create-user-page">
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="flex items-center gap-2 text-lg">
            <UserPlus className="h-5 w-5 text-blue-600" /> Create User &amp; Assign Module Access
          </CardTitle>
          <p className="text-xs text-slate-500">
            One-page flow to create a new user, assign their role, decide which institute/branch they belong to, and check exactly which modules they can access. Picking a role pre-fills the standard permissions for that role — you can tweak from there.
          </p>
        </CardHeader>
        <CardContent className="space-y-4">
          {result ? (
            <div className="space-y-3" data-testid="create-user-result">
              <div className="rounded-lg border border-green-200 bg-green-50 dark:bg-green-950 dark:border-green-900 p-4">
                <div className="font-semibold text-green-900 dark:text-green-100 flex items-center gap-2">
                  <CheckCheck className="h-4 w-4" /> User created — share these credentials once
                </div>
                <div className="grid grid-cols-3 gap-2 mt-2 text-sm">
                  <div className="text-slate-500">Email</div><div className="col-span-2 font-mono break-all" data-testid="result-email">{result.email}</div>
                  <div className="text-slate-500">Password</div><div className="col-span-2 font-mono select-all font-bold" data-testid="result-password">{result.password}</div>
                  <div className="text-slate-500">Role</div><div className="col-span-2"><Badge>{result.role}</Badge></div>
                </div>
                <div className="flex gap-2 mt-3">
                  <Button size="sm" variant="outline" onClick={copyCreds} data-testid="result-copy"><Copy className="h-3.5 w-3.5 mr-1" /> Copy credentials</Button>
                  <Button size="sm" onClick={resetForm} data-testid="result-create-another"><UserPlus className="h-3.5 w-3.5 mr-1" /> Create another user</Button>
                </div>
              </div>
            </div>
          ) : (
            <>
              {/* Identity */}
              <div className="grid grid-cols-2 gap-3">
                <div><Label>Full Name *</Label><Input value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} data-testid="cu-name" /></div>
                <div><Label>Email *</Label><Input type="email" value={form.email} onChange={(e) => setForm((f) => ({ ...f, email: e.target.value }))} data-testid="cu-email" /></div>
                <div><Label>Phone</Label><Input value={form.phone} onChange={(e) => setForm((f) => ({ ...f, phone: e.target.value }))} data-testid="cu-phone" /></div>
                <div>
                  <Label>Role *</Label>
                  <Select value={form.role} onValueChange={(role) => setForm((f) => ({
                    ...f,
                    role,
                    // For custom role, default to the read-only preset (Chairman / Trustee use-case)
                    permissions: role === '__custom__' ? [...VIEW_ONLY_PRESET] : [...(ROLE_PRESETS[role] || [])],
                    // Custom roles imply cross-org viewing; flip it on as a sensible default (user can still toggle)
                    cross_entity: role === '__custom__' ? true : f.cross_entity,
                  }))}>
                    <SelectTrigger data-testid="cu-role"><SelectValue /></SelectTrigger>
                    <SelectContent>{ROLE_OPTIONS.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}</SelectContent>
                  </Select>
                  {form.role === '__custom__' && (
                    <Input
                      className="mt-2"
                      placeholder="e.g. Chairman, Trustee, Auditor"
                      value={form.custom_role}
                      onChange={(e) => setForm((f) => ({ ...f, custom_role: e.target.value }))}
                      data-testid="cu-custom-role"
                    />
                  )}
                </div>
                <div>
                  <Label>Institute / Branch</Label>
                  <Select
                    value={form.entity_id || 'NONE'}
                    onValueChange={(v) => setForm((f) => ({ ...f, entity_id: v === 'NONE' ? '' : v }))}
                    disabled={form.cross_entity}
                  >
                    <SelectTrigger data-testid="cu-entity"><SelectValue placeholder="— select —" /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="NONE">— None —</SelectItem>
                      {entities.map((e) => (
                        <SelectItem key={e.entity_id} value={e.entity_id}>
                          {'\u00A0\u00A0'.repeat(Math.max(0, e.level || 0))}{e.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="col-span-2">
                  <div className={'flex items-start gap-3 rounded-md border p-3 ' + (form.cross_entity ? 'border-purple-300 bg-purple-50 dark:bg-purple-950' : 'border-slate-200 dark:border-slate-800')}>
                    <Switch
                      checked={form.cross_entity}
                      onCheckedChange={(v) => setForm((f) => ({ ...f, cross_entity: !!v, entity_id: v ? '' : f.entity_id }))}
                      data-testid="cu-cross-entity"
                    />
                    <div className="flex-1">
                      <Label className="text-sm font-semibold cursor-pointer" onClick={() => setForm((f) => ({ ...f, cross_entity: !f.cross_entity, entity_id: !f.cross_entity ? '' : f.entity_id }))}>
                        Cross-Institute Access {form.cross_entity && <Badge className="ml-2 bg-purple-600">ALL INSTITUTES</Badge>}
                      </Label>
                      <p className="text-xs text-slate-500 mt-0.5">
                        Turn on for users like <strong>Chairman, Trustee, Auditor, Board Member</strong> who should see data across every institute / branch. The Institute / Branch field is ignored when this is on.
                      </p>
                    </div>
                  </div>
                </div>
                <div>
                  <Label>Department</Label>
                  <Input list="cu-dept-list" value={form.department} onChange={(e) => setForm((f) => ({ ...f, department: e.target.value }))} data-testid="cu-dept" />
                  <datalist id="cu-dept-list">{meta.departments?.map((d) => <option key={d} value={d} />)}</datalist>
                </div>
                <div>
                  <Label>Designation</Label>
                  <Input list="cu-desig-list" value={form.designation} onChange={(e) => setForm((f) => ({ ...f, designation: e.target.value }))} data-testid="cu-designation" />
                  <datalist id="cu-desig-list">{meta.designations?.map((d) => <option key={d} value={d} />)}</datalist>
                </div>
                <div>
                  <Label>Category</Label>
                  <Select value={form.category} onValueChange={(v) => setForm((f) => ({ ...f, category: v }))}>
                    <SelectTrigger data-testid="cu-category"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {['Teaching', 'Non-Teaching', 'Technical', 'Admin'].map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
                <div className="col-span-2">
                  <Label>Temp Password *</Label>
                  <div className="flex gap-2">
                    <Input value={form.password} onChange={(e) => setForm((f) => ({ ...f, password: e.target.value }))} data-testid="cu-password" />
                    <Button type="button" variant="outline" onClick={() => setForm((f) => ({ ...f, password: genPassword() }))} data-testid="cu-regenerate">
                      <RefreshCw className="h-4 w-4" />
                    </Button>
                  </div>
                </div>
              </div>

              {/* Module Access */}
              <div className="border-t pt-3">
                <div className="flex items-center justify-between mb-2">
                  <div>
                    <Label className="text-sm font-semibold">Module Access</Label>
                    <p className="text-xs text-slate-500">Selected permissions ({form.permissions.length}). Picking a role pre-fills sensible defaults.</p>
                  </div>
                  <div className="flex gap-2">
                    <Button size="sm" variant="outline" onClick={() => setForm((f) => ({ ...f, permissions: [] }))} data-testid="cu-clear-perms">
                      <X className="h-3.5 w-3.5 mr-1" /> Clear all
                    </Button>
                  </div>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {MODULES.map((m) => {
                    const allOn = m.perms.every((p) => form.permissions.includes(p));
                    const someOn = m.perms.some((p) => form.permissions.includes(p));
                    return (
                      <div key={m.key} className={'rounded-md border p-2 ' + (allOn ? 'bg-blue-50 dark:bg-blue-950 border-blue-200' : someOn ? 'bg-amber-50 dark:bg-amber-950 border-amber-200' : 'bg-slate-50 dark:bg-slate-900')} data-testid={`cu-module-${m.key}`}>
                        <div className="flex items-center justify-between mb-1">
                          <div className="font-medium text-sm">{m.title}</div>
                          <Switch checked={allOn} onCheckedChange={(v) => toggleModule(m.perms, !!v)} data-testid={`cu-module-toggle-${m.key}`} />
                        </div>
                        <div className="grid grid-cols-2 gap-1">
                          {m.perms.map((p) => (
                            <label key={p} className="flex items-center gap-1.5 text-xs cursor-pointer">
                              <Checkbox checked={form.permissions.includes(p)} onCheckedChange={() => togglePerm(p)} data-testid={`cu-perm-${p}`} />
                              <span className="text-slate-600 dark:text-slate-300">{p.split('.').slice(1).join('.')}</span>
                            </label>
                          ))}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              <div className="flex gap-2 pt-2 justify-end">
                <Button variant="ghost" onClick={resetForm} disabled={submitting}>Reset</Button>
                <Button onClick={submit} disabled={submitting} data-testid="cu-submit">
                  {submitting ? <Loader2 className="h-4 w-4 mr-1 animate-spin" /> : <ShieldCheck className="h-4 w-4 mr-1" />}
                  Create User
                </Button>
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

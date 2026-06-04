import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useAuth } from '../context/AuthContext';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Badge } from '../components/ui/badge';
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter
} from '../components/ui/dialog';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue
} from '../components/ui/select';
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow
} from '../components/ui/table';
import {
  GitBranch, Plus, ChevronRight, ChevronDown, Building2, Users, Calendar,
  FileText, DollarSign, Loader2, RefreshCw, Sparkles, Pencil, MapPin
} from 'lucide-react';
import { toast } from 'sonner';
import { API_BASE as API } from '../lib/apiBase';

const headers = () => {
  const t = localStorage.getItem('hrms-token');
  return t ? { Authorization: `Bearer ${t}` } : {};
};
const jheaders = () => ({ 'Content-Type': 'application/json', ...headers() });

const ENTITY_TYPES = [
  'Trust / Holding', 'University (UGC)', 'Engineering (AICTE)', 'Polytechnic',
  'School', 'Junior College', 'Coaching', 'Branch', 'Sub-branch', 'Other'
];

// Iteratively flatten a tree into a list of {node, depth, hasChildren, parentId}
function flattenTree(roots) {
  const out = [];
  const stack = [];
  const rootsCopy = [...(roots || [])];
  for (let i = rootsCopy.length - 1; i >= 0; i--) {
    stack.push({ node: rootsCopy[i], depth: 0 });
  }
  while (stack.length) {
    const { node, depth } = stack.pop();
    const children = node.children || [];
    out.push({
      entity_id: node.entity_id,
      name: node.name,
      type: node.type,
      city: node.city,
      state: node.state,
      parent_entity_id: node.parent_entity_id,
      depth,
      hasChildren: children.length > 0,
      raw: node,
    });
    for (let i = children.length - 1; i >= 0; i--) {
      stack.push({ node: children[i], depth: depth + 1 });
    }
  }
  return out;
}

// Compute descendant id set for collapse/expand operations
function descendantsOf(flat, entityId) {
  const idx = flat.findIndex((n) => n.entity_id === entityId);
  if (idx === -1) return new Set();
  const baseDepth = flat[idx].depth;
  const ids = new Set();
  for (let i = idx + 1; i < flat.length; i++) {
    if (flat[i].depth <= baseDepth) break;
    ids.add(flat[i].entity_id);
  }
  return ids;
}

export default function Branches() {
  const { user } = useAuth();
  const canEdit = ['super_admin', 'admin'].includes(user?.role);
  const isSuperAdmin = user?.role === 'super_admin';

  const [loading, setLoading] = useState(true);
  const [tree, setTree] = useState({ roots: [] });
  const [dashboard, setDashboard] = useState({ kpis: {}, breakdown: [], scope_count: 0 });
  const [collapsed, setCollapsed] = useState(new Set());
  const [selected, setSelected] = useState(null);
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState(null);
  const [seedOpen, setSeedOpen] = useState(false);
  const [form, setForm] = useState({
    name: '', type: 'Branch', code: '', city: '', state: '',
    contact_email: '', contact_phone: '', address: '', parent_entity_id: ''
  });
  const [seedForm, setSeedForm] = useState({
    name: 'Sanjay Ghodawat Trust', code: 'SGT', city: 'Kolhapur', state: 'Maharashtra'
  });
  const [submitting, setSubmitting] = useState(false);

  const fetchTree = useCallback(async () => {
    try {
      const res = await fetch(API + '/api/branches/tree', { headers: headers() });
      const data = await res.json();
      setTree(data || { roots: [] });
    } catch (e) {
      toast.error('Failed to load entity tree');
    }
  }, []);

  const fetchDashboard = useCallback(async (entityId) => {
    try {
      const qs = entityId ? '?entity_id=' + encodeURIComponent(entityId) : '';
      const res = await fetch(API + '/api/branches/consolidated-dashboard' + qs, { headers: headers() });
      const data = await res.json();
      setDashboard(data || { kpis: {}, breakdown: [], scope_count: 0 });
    } catch (e) {
      toast.error('Failed to load consolidated dashboard');
    }
  }, []);

  const refresh = useCallback(async () => {
    setLoading(true);
    await Promise.all([fetchTree(), fetchDashboard(selected?.entity_id)]);
    setLoading(false);
  }, [fetchTree, fetchDashboard, selected]);

  useEffect(() => { refresh(); /* eslint-disable-next-line */ }, []);

  const handleSelect = (node) => {
    setSelected(node);
    fetchDashboard(node.entity_id);
  };

  const toggleNode = (id) => {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const handleAddChild = (parent) => {
    setEditing(null);
    setForm({
      name: '', type: 'Branch', code: '',
      city: parent.city || '', state: parent.state || '',
      contact_email: '', contact_phone: '', address: '',
      parent_entity_id: parent.entity_id
    });
    setShowForm(true);
  };

  const handleAddRoot = () => {
    setEditing(null);
    setForm({ name: '', type: 'Trust / Holding', code: '', city: '', state: '', contact_email: '', contact_phone: '', address: '', parent_entity_id: '' });
    setShowForm(true);
  };

  const handleEdit = (node) => {
    setEditing(node);
    setForm({
      name: node.name || '',
      type: node.type || 'Branch',
      code: node.code || '',
      city: node.city || '',
      state: node.state || '',
      contact_email: node.contact_email || '',
      contact_phone: node.contact_phone || '',
      address: node.address || '',
      parent_entity_id: node.parent_entity_id || ''
    });
    setShowForm(true);
  };

  const submitForm = async () => {
    const name = (form.name || '').trim();
    const code = (form.code || '').trim();
    const type = (form.type || '').trim();
    if (!name || !code || !type) {
      toast.error('Name, type and code are required');
      return;
    }
    setSubmitting(true);
    try {
      const payload = { ...form };
      if (!payload.parent_entity_id) payload.parent_entity_id = null;
      const url = editing
        ? API + '/api/entities/' + editing.entity_id
        : API + '/api/entities';
      const method = editing ? 'PUT' : 'POST';
      const res = await fetch(url, { method, headers: jheaders(), body: JSON.stringify(payload) });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Save failed');
      }
      toast.success(editing ? 'Branch updated' : 'Branch created');
      setShowForm(false);
      await refresh();
    } catch (e) {
      toast.error(e.message || 'Save failed');
    } finally {
      setSubmitting(false);
    }
  };

  const seedTrustRoot = async () => {
    setSubmitting(true);
    try {
      const res = await fetch(API + '/api/branches/seed-trust-root', {
        method: 'POST', headers: jheaders(), body: JSON.stringify(seedForm)
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Seed failed');
      toast.success(data.message || 'Trust root created');
      setSeedOpen(false);
      await refresh();
    } catch (e) {
      toast.error(e.message || 'Seed failed');
    } finally {
      setSubmitting(false);
    }
  };

  const rebuildAncestors = async () => {
    setSubmitting(true);
    try {
      const res = await fetch(API + '/api/branches/rebuild-ancestors', { method: 'POST', headers: jheaders() });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Rebuild failed');
      toast.success('Rebuilt ' + data.updated + ' entity rows');
      await refresh();
    } catch (e) {
      toast.error(e.message || 'Rebuild failed');
    } finally {
      setSubmitting(false);
    }
  };

  const flat = useMemo(() => flattenTree(tree.roots || []), [tree]);

  // Hide rows whose ancestor is collapsed
  const visibleRows = useMemo(() => {
    if (collapsed.size === 0) return flat;
    const hidden = new Set();
    for (const id of collapsed) {
      const desc = descendantsOf(flat, id);
      desc.forEach((d) => hidden.add(d));
    }
    return flat.filter((r) => !hidden.has(r.entity_id));
  }, [flat, collapsed]);

  const fmtINR = (n) => '\u20B9' + (Number(n) || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });

  return (
    <div className="space-y-6" data-testid="branches-page">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-2xl md:text-3xl font-bold tracking-tight flex items-center gap-2">
            <GitBranch className="h-7 w-7 text-blue-600" /> Branches &amp; Multi-City Roll-up
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            Hierarchical view of every institute / branch / sub-branch. Select a node to roll up KPIs across all its descendants.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={refresh} disabled={loading} data-testid="branches-refresh-btn">
            <RefreshCw className={'h-4 w-4 mr-2 ' + (loading ? 'animate-spin' : '')} /> Refresh
          </Button>
          {canEdit ? (
            <Button onClick={handleAddRoot} data-testid="branches-add-root-btn">
              <Plus className="h-4 w-4 mr-2" /> Add Branch
            </Button>
          ) : null}
          {isSuperAdmin ? (
            <Button variant="secondary" onClick={() => setSeedOpen(true)} data-testid="branches-seed-btn">
              <Sparkles className="h-4 w-4 mr-2" /> Seed Trust Root
            </Button>
          ) : null}
          {isSuperAdmin ? (
            <Button variant="ghost" onClick={rebuildAncestors} disabled={submitting} data-testid="branches-rebuild-btn">
              <RefreshCw className="h-4 w-4 mr-2" /> Rebuild Ancestors
            </Button>
          ) : null}
        </div>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <Card data-testid="kpi-employees">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm font-medium text-slate-500 flex items-center gap-2">
              <Users className="h-4 w-4" /> Total Employees
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-3xl font-bold">{dashboard.kpis?.total_employees ?? 0}</div>
            <div className="text-xs text-slate-500 mt-1">
              across {dashboard.scope_count || 0} {dashboard.scope_count === 1 ? 'entity' : 'entities'}
            </div>
          </CardContent>
        </Card>
        <Card data-testid="kpi-present">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm font-medium text-slate-500 flex items-center gap-2">
              <Calendar className="h-4 w-4" /> Present Today
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-3xl font-bold">{dashboard.kpis?.present_today ?? 0}</div>
            <div className="text-xs text-slate-500 mt-1">{dashboard.kpis?.attendance_percent ?? 0}% attendance</div>
          </CardContent>
        </Card>
        <Card data-testid="kpi-pending-leaves">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm font-medium text-slate-500 flex items-center gap-2">
              <FileText className="h-4 w-4" /> Pending Leaves
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-3xl font-bold">{dashboard.kpis?.pending_leaves ?? 0}</div>
          </CardContent>
        </Card>
        <Card data-testid="kpi-payroll">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm font-medium text-slate-500 flex items-center gap-2">
              <DollarSign className="h-4 w-4" /> Monthly Payroll
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">{fmtINR(dashboard.kpis?.monthly_payroll || 0)}</div>
          </CardContent>
        </Card>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <Card className="lg:col-span-1">
          <CardHeader className="pb-2">
            <CardTitle className="text-base flex items-center justify-between">
              <span>Entity Tree</span>
              {selected ? (
                <Button size="sm" variant="ghost" onClick={() => { setSelected(null); fetchDashboard(); }}
                        data-testid="branches-clear-selection">
                  Clear
                </Button>
              ) : null}
            </CardTitle>
          </CardHeader>
          <CardContent className="px-2">
            {loading ? (
              <div className="flex items-center justify-center py-10 text-slate-500">
                <Loader2 className="h-5 w-5 animate-spin mr-2" /> Loading...
              </div>
            ) : visibleRows.length === 0 ? (
              <div className="py-8 text-center text-sm text-slate-500">
                No entities yet. Click "Add Branch" to create one.
              </div>
            ) : (
              <div className="space-y-1 max-h-[60vh] overflow-y-auto">
                {visibleRows.map((row) => {
                  const isCollapsed = collapsed.has(row.entity_id);
                  const isSelected = selected?.entity_id === row.entity_id;
                  return (
                    <div
                      key={row.entity_id}
                      data-testid={'branch-node-' + row.entity_id}
                      className={'group flex items-center gap-2 py-2 px-2 rounded-md transition-colors hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer ' + (isSelected ? 'bg-blue-50 dark:bg-blue-950 ring-1 ring-blue-300' : '')}
                      style={{ paddingLeft: (row.depth * 20 + 8) + 'px' }}
                      onClick={() => handleSelect(row.raw)}
                    >
                      {row.hasChildren ? (
                        <button
                          type="button"
                          onClick={(e) => { e.stopPropagation(); toggleNode(row.entity_id); }}
                          className="p-0.5 rounded hover:bg-slate-200 dark:hover:bg-slate-700"
                          data-testid={'branch-toggle-' + row.entity_id}
                        >
                          {isCollapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                        </button>
                      ) : (
                        <span className="w-5 inline-block" />
                      )}
                      <Building2 className="h-4 w-4 text-slate-500" />
                      <span className="font-medium text-sm">{row.name}</span>
                      <Badge variant="outline" className="text-xs">{row.type}</Badge>
                      {row.city ? (
                        <span className="text-xs text-slate-500 flex items-center gap-1">
                          <MapPin className="h-3 w-3" />{row.city}{row.state ? (', ' + row.state) : ''}
                        </span>
                      ) : null}
                      <span className="ml-auto flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                        {canEdit ? (
                          <Button size="sm" variant="ghost" className="h-7 px-2"
                                  onClick={(e) => { e.stopPropagation(); handleAddChild(row.raw); }}
                                  data-testid={'branch-add-child-' + row.entity_id}>
                            <Plus className="h-3 w-3" />
                          </Button>
                        ) : null}
                        {canEdit ? (
                          <Button size="sm" variant="ghost" className="h-7 px-2"
                                  onClick={(e) => { e.stopPropagation(); handleEdit(row.raw); }}
                                  data-testid={'branch-edit-' + row.entity_id}>
                            <Pencil className="h-3 w-3" />
                          </Button>
                        ) : null}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader className="pb-2">
            <CardTitle className="text-base">
              {selected ? ('Roll-up under: ' + selected.name) : 'All Branches (Root Roll-up)'}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <Table data-testid="branches-breakdown-table">
                <TableHeader>
                  <TableRow>
                    <TableHead>Branch</TableHead>
                    <TableHead>City</TableHead>
                    <TableHead className="text-right">Staff</TableHead>
                    <TableHead className="text-right">Present</TableHead>
                    <TableHead className="text-right">Att %</TableHead>
                    <TableHead className="text-right">Pending Leaves</TableHead>
                    <TableHead className="text-right">Payroll</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(dashboard.breakdown || []).length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={7} className="text-center text-slate-500 py-6">No data</TableCell>
                    </TableRow>
                  ) : (
                    dashboard.breakdown.map((b) => (
                      <TableRow key={b.entity_id} data-testid={'breakdown-row-' + b.entity_id}>
                        <TableCell className="font-medium">
                          <span style={{ paddingLeft: ((b.level || 0) * 8) + 'px' }} className="inline-block">
                            {b.name}
                          </span>
                          <div className="text-xs text-slate-500">{b.type}</div>
                        </TableCell>
                        <TableCell className="text-sm">{b.city || '-'}{b.state ? (', ' + b.state) : ''}</TableCell>
                        <TableCell className="text-right">{b.employees}</TableCell>
                        <TableCell className="text-right">{b.present_today}</TableCell>
                        <TableCell className="text-right">{b.attendance_percent}%</TableCell>
                        <TableCell className="text-right">{b.pending_leaves}</TableCell>
                        <TableCell className="text-right">{fmtINR(b.monthly_payroll)}</TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      </div>

      <Dialog open={showForm} onOpenChange={setShowForm}>
        <DialogContent className="max-w-lg" data-testid="branches-form-dialog">
          <DialogHeader>
            <DialogTitle>{editing ? 'Edit Branch' : 'Add Branch'}</DialogTitle>
            <DialogDescription>
              {editing
                ? 'Update branch details. Moving a parent will cascade ancestors automatically.'
                : 'Create a new branch under a parent (or leave parent empty for a root).'}
            </DialogDescription>
          </DialogHeader>
          <div className="grid grid-cols-2 gap-3">
            <div className="col-span-2">
              <Label>Parent</Label>
              <Select
                value={form.parent_entity_id || 'NONE'}
                onValueChange={(v) => setForm((f) => ({ ...f, parent_entity_id: v === 'NONE' ? '' : v }))}
              >
                <SelectTrigger data-testid="branches-form-parent"><SelectValue placeholder="(No parent - root)" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="NONE">(No parent - root entity)</SelectItem>
                  {flat
                    .filter((e) => !editing || e.entity_id !== editing.entity_id)
                    .map((e) => (
                      <SelectItem key={e.entity_id} value={e.entity_id}>
                        {'\u00A0\u00A0'.repeat(e.depth)}{e.name} ({e.type})
                      </SelectItem>
                    ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Name *</Label>
              <Input value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} data-testid="branches-form-name" />
            </div>
            <div>
              <Label>Code *</Label>
              <Input value={form.code} onChange={(e) => setForm((f) => ({ ...f, code: e.target.value }))} data-testid="branches-form-code" />
            </div>
            <div>
              <Label>Type *</Label>
              <Select value={form.type} onValueChange={(v) => setForm((f) => ({ ...f, type: v }))}>
                <SelectTrigger data-testid="branches-form-type"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {ENTITY_TYPES.map((t) => <SelectItem key={t} value={t}>{t}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>City</Label>
              <Input value={form.city} onChange={(e) => setForm((f) => ({ ...f, city: e.target.value }))} data-testid="branches-form-city" />
            </div>
            <div>
              <Label>State</Label>
              <Input value={form.state} onChange={(e) => setForm((f) => ({ ...f, state: e.target.value }))} data-testid="branches-form-state" />
            </div>
            <div>
              <Label>Contact Email</Label>
              <Input value={form.contact_email} onChange={(e) => setForm((f) => ({ ...f, contact_email: e.target.value }))} data-testid="branches-form-email" />
            </div>
            <div>
              <Label>Contact Phone</Label>
              <Input value={form.contact_phone} onChange={(e) => setForm((f) => ({ ...f, contact_phone: e.target.value }))} data-testid="branches-form-phone" />
            </div>
            <div className="col-span-2">
              <Label>Address</Label>
              <Input value={form.address} onChange={(e) => setForm((f) => ({ ...f, address: e.target.value }))} data-testid="branches-form-address" />
            </div>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setShowForm(false)}>Cancel</Button>
            <Button onClick={submitForm} disabled={submitting} data-testid="branches-form-submit">
              {submitting ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null}
              {editing ? 'Save Changes' : 'Create Branch'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={seedOpen} onOpenChange={setSeedOpen}>
        <DialogContent data-testid="branches-seed-dialog">
          <DialogHeader>
            <DialogTitle>Seed Trust / Holding Root</DialogTitle>
            <DialogDescription>
              Creates a single top-level Trust entity and automatically re-parents every existing root entity under it.
              Safe to run multiple times - reruns are no-ops if the code already exists.
            </DialogDescription>
          </DialogHeader>
          <div className="grid grid-cols-2 gap-3">
            <div className="col-span-2">
              <Label>Name</Label>
              <Input value={seedForm.name} onChange={(e) => setSeedForm((f) => ({ ...f, name: e.target.value }))} data-testid="seed-form-name" />
            </div>
            <div>
              <Label>Code</Label>
              <Input value={seedForm.code} onChange={(e) => setSeedForm((f) => ({ ...f, code: e.target.value }))} data-testid="seed-form-code" />
            </div>
            <div>
              <Label>City</Label>
              <Input value={seedForm.city} onChange={(e) => setSeedForm((f) => ({ ...f, city: e.target.value }))} data-testid="seed-form-city" />
            </div>
            <div className="col-span-2">
              <Label>State</Label>
              <Input value={seedForm.state} onChange={(e) => setSeedForm((f) => ({ ...f, state: e.target.value }))} data-testid="seed-form-state" />
            </div>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setSeedOpen(false)}>Cancel</Button>
            <Button onClick={seedTrustRoot} disabled={submitting} data-testid="seed-form-submit">
              {submitting ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null}
              Seed Trust
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

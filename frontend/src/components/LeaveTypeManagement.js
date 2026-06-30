/**
 * Leave Type Manager — Super Admin (global) + HR/Institute Admin (entity-specific).
 *
 * Built-in types (CL, EL, ML, etc.) are read-only. Custom types can be created,
 * renamed, soft-deactivated, or hard-deleted (only when no leave request uses them).
 */
import React, { useState, useEffect, useCallback } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from './ui/card';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Badge } from './ui/badge';
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow
} from './ui/table';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue
} from './ui/select';
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger
} from './ui/dialog';
import { Switch } from './ui/switch';
import { Plus, Trash2, Pencil, Loader2, Globe, Building2, Lock } from 'lucide-react';
import { toast } from 'sonner';
import { API_BASE as API_URL } from '../lib/apiBase';
import { safeJson } from '../lib/safeJson';

const headers = () => {
  const t = localStorage.getItem('hrms-token');
  return t ? { 'Authorization': `Bearer ${t}`, 'Content-Type': 'application/json' } : { 'Content-Type': 'application/json' };
};

export function LeaveTypeManagement({ entityId, currentUser }) {
  const role = (currentUser?.role || '').toLowerCase();
  const canManageGlobal = ['super_admin', 'admin'].includes(role);
  const canManageEntity = ['super_admin', 'admin', 'hr', 'institute_admin', 'branch_admin'].includes(role);

  const [types, setTypes] = useState([]);
  const [loading, setLoading] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const [editing, setEditing] = useState(null);
  const [form, setForm] = useState({
    name: '', scope: canManageGlobal ? 'global' : 'entity',
    default_quota: 0, allow_negative_balance: false, description: '',
  });

  const fetchTypes = useCallback(async () => {
    setLoading(true);
    try {
      const url = new URL(`${API_URL}/api/leaves/types`);
      url.searchParams.set('include_inactive', 'true');
      if (entityId) url.searchParams.set('entity_id', entityId);
      const res = await fetch(url, { headers: headers(), credentials: 'include' });
      const data = await safeJson(res);
      if (!res.ok) throw new Error(data.detail || 'Failed to load leave types');
      setTypes(Array.isArray(data) ? data : []);
    } catch (e) {
      toast.error(e.message);
    } finally {
      setLoading(false);
    }
  }, [entityId]);

  useEffect(() => { fetchTypes(); }, [fetchTypes]);

  const submitCreate = async () => {
    if (!form.name.trim()) { toast.error('Name is required'); return; }
    try {
      const u = new URL(`${API_URL}/api/leaves/types`);
      u.searchParams.set('name', form.name.trim());
      u.searchParams.set('scope', form.scope);
      if (form.scope === 'entity' && entityId) u.searchParams.set('entity_id', entityId);
      u.searchParams.set('default_quota', String(form.default_quota || 0));
      u.searchParams.set('allow_negative_balance', String(!!form.allow_negative_balance));
      if (form.description) u.searchParams.set('description', form.description);
      const res = await fetch(u, { method: 'POST', headers: headers(), credentials: 'include' });
      const d = await safeJson(res);
      if (!res.ok) throw new Error(d.detail || 'Failed to create');
      toast.success(`Created '${d.name}'`);
      setShowCreate(false);
      setForm({ name: '', scope: form.scope, default_quota: 0, allow_negative_balance: false, description: '' });
      fetchTypes();
    } catch (e) { toast.error(e.message); }
  };

  const submitEdit = async () => {
    if (!editing) return;
    try {
      const u = new URL(`${API_URL}/api/leaves/types/${editing.id}`);
      if (editing.name) u.searchParams.set('name', editing.name);
      u.searchParams.set('default_quota', String(editing.default_quota || 0));
      u.searchParams.set('allow_negative_balance', String(!!editing.allow_negative_balance));
      if (editing.description !== undefined) u.searchParams.set('description', editing.description || '');
      u.searchParams.set('is_active', String(editing.is_active !== false));
      const res = await fetch(u, { method: 'PUT', headers: headers(), credentials: 'include' });
      const d = await safeJson(res);
      if (!res.ok) throw new Error(d.detail || 'Failed to update');
      toast.success(`Updated '${d.name}'`);
      setEditing(null);
      fetchTypes();
    } catch (e) { toast.error(e.message); }
  };

  const onToggleActive = async (t) => {
    try {
      const u = new URL(`${API_URL}/api/leaves/types/${t.id}`);
      u.searchParams.set('is_active', String(!t.is_active));
      const res = await fetch(u, { method: 'PUT', headers: headers(), credentials: 'include' });
      const d = await safeJson(res);
      if (!res.ok) throw new Error(d.detail || 'Failed');
      toast.success(`'${d.name}' is now ${d.is_active ? 'active' : 'inactive'}`);
      fetchTypes();
    } catch (e) { toast.error(e.message); }
  };

  const onDelete = async (t) => {
    if (!window.confirm(
      `Delete '${t.name}'?\n\n` +
      `Soft-delete will deactivate the type. Choose "Hard delete" if you want to remove it ` +
      `entirely (only works if no leave requests use it).`
    )) return;
    const hard = window.confirm(`Hard-delete '${t.name}'? Click OK to permanently delete, Cancel for soft-delete.`);
    try {
      const u = new URL(`${API_URL}/api/leaves/types/${t.id}`);
      u.searchParams.set('hard', String(hard));
      const res = await fetch(u, { method: 'DELETE', headers: headers(), credentials: 'include' });
      const d = await safeJson(res);
      if (!res.ok) throw new Error(d.detail || 'Failed');
      toast.success(d.message);
      fetchTypes();
    } catch (e) { toast.error(e.message); }
  };

  if (!canManageEntity) return null;

  return (
    <Card data-testid="leave-type-management">
      <CardHeader className="pb-3 flex flex-row items-center justify-between space-y-0">
        <div>
          <CardTitle className="text-base">Leave Type Manager</CardTitle>
          <p className="text-xs text-slate-500 mt-1">
            {canManageGlobal ? 'Create campus-wide (global) or entity-specific types.' : 'Create entity-specific leave types for your institute.'}
          </p>
        </div>
        <Dialog open={showCreate} onOpenChange={setShowCreate}>
          <DialogTrigger asChild>
            <Button className="bg-[#DC2626] hover:bg-[#B91C1C] text-white" data-testid="lt-add-btn">
              <Plus className="w-4 h-4 mr-1" /> Add Leave Type
            </Button>
          </DialogTrigger>
          <DialogContent className="max-w-md" data-testid="lt-create-dialog">
            <DialogHeader>
              <DialogTitle>New Leave Type</DialogTitle>
            </DialogHeader>
            <div className="space-y-3">
              <div className="space-y-1">
                <Label>Name *</Label>
                <Input
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  placeholder="e.g. Bereavement Leave"
                  data-testid="lt-form-name"
                />
              </div>
              <div className="space-y-1">
                <Label>Scope</Label>
                <Select value={form.scope} onValueChange={(v) => setForm({ ...form, scope: v })}>
                  <SelectTrigger data-testid="lt-form-scope"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {canManageGlobal && <SelectItem value="global">Global (campus-wide)</SelectItem>}
                    <SelectItem value="entity">Entity (this institute/branch)</SelectItem>
                  </SelectContent>
                </Select>
                {form.scope === 'entity' && !entityId && (
                  <p className="text-[10px] text-amber-600">Pick an Institute/Branch in the top selector first.</p>
                )}
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <Label>Default Quota (days)</Label>
                  <Input
                    type="number"
                    min="0"
                    value={form.default_quota}
                    onChange={(e) => setForm({ ...form, default_quota: Number(e.target.value) || 0 })}
                    data-testid="lt-form-quota"
                  />
                </div>
                <div className="space-y-1">
                  <Label className="flex items-center gap-2">Allow negative balance?</Label>
                  <div className="pt-2">
                    <Switch
                      checked={form.allow_negative_balance}
                      onCheckedChange={(v) => setForm({ ...form, allow_negative_balance: v })}
                      data-testid="lt-form-allow-neg"
                    />
                  </div>
                </div>
              </div>
              <div className="space-y-1">
                <Label>Description (optional)</Label>
                <Input
                  value={form.description}
                  onChange={(e) => setForm({ ...form, description: e.target.value })}
                  data-testid="lt-form-desc"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <Button variant="outline" onClick={() => setShowCreate(false)} data-testid="lt-form-cancel">Cancel</Button>
                <Button onClick={submitCreate} className="bg-[#DC2626] hover:bg-[#B91C1C] text-white" data-testid="lt-form-save">
                  Create
                </Button>
              </div>
            </div>
          </DialogContent>
        </Dialog>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        {loading ? (
          <div className="text-center py-8 text-slate-500" data-testid="lt-loading">
            <Loader2 className="w-5 h-5 animate-spin mx-auto mb-2" /> Loading...
          </div>
        ) : (
          <Table data-testid="lt-table">
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Scope</TableHead>
                <TableHead className="text-center">Default Quota</TableHead>
                <TableHead className="text-center">Status</TableHead>
                <TableHead className="text-center">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {types.map(t => (
                <TableRow key={t.id} data-testid={`lt-row-${t.id}`}>
                  <TableCell>
                    <div className="font-medium text-sm">{t.name}</div>
                    {t.description && <div className="text-[11px] text-slate-500">{t.description}</div>}
                  </TableCell>
                  <TableCell>
                    {t.scope === 'builtin' ? (
                      <Badge variant="outline" className="text-[10px] border-slate-300 text-slate-600">
                        <Lock className="w-2.5 h-2.5 mr-1" /> Built-in
                      </Badge>
                    ) : t.scope === 'global' ? (
                      <Badge className="bg-purple-100 text-purple-700 text-[10px]">
                        <Globe className="w-2.5 h-2.5 mr-1" /> Global
                      </Badge>
                    ) : (
                      <Badge className="bg-blue-100 text-blue-700 text-[10px]">
                        <Building2 className="w-2.5 h-2.5 mr-1" /> Entity
                      </Badge>
                    )}
                  </TableCell>
                  <TableCell className="text-center text-sm font-mono">{t.default_quota || 0}</TableCell>
                  <TableCell className="text-center">
                    {t.is_active !== false ? (
                      <Badge className="bg-green-100 text-green-700 text-[10px]">Active</Badge>
                    ) : (
                      <Badge className="bg-slate-200 text-slate-600 text-[10px]">Inactive</Badge>
                    )}
                  </TableCell>
                  <TableCell className="text-center">
                    {t.editable ? (
                      <div className="flex gap-1 justify-center">
                        <Button size="sm" variant="ghost" className="h-7 w-7 p-0"
                          onClick={() => setEditing({ ...t })} data-testid={`lt-edit-${t.id}`}>
                          <Pencil className="w-3 h-3" />
                        </Button>
                        <Button size="sm" variant="ghost" className="h-7 w-7 p-0"
                          onClick={() => onToggleActive(t)} data-testid={`lt-toggle-${t.id}`}
                          title={t.is_active !== false ? 'Deactivate' : 'Reactivate'}>
                          <Switch checked={t.is_active !== false} className="pointer-events-none scale-75" />
                        </Button>
                        <Button size="sm" variant="ghost" className="h-7 w-7 p-0 text-red-600"
                          onClick={() => onDelete(t)} data-testid={`lt-delete-${t.id}`}>
                          <Trash2 className="w-3 h-3" />
                        </Button>
                      </div>
                    ) : (
                      <span className="text-[10px] text-slate-400">read-only</span>
                    )}
                  </TableCell>
                </TableRow>
              ))}
              {types.length === 0 && (
                <TableRow>
                  <TableCell colSpan={5} className="text-center text-slate-500 py-6" data-testid="lt-empty">
                    No leave types yet.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        )}
      </CardContent>

      {editing && (
        <Dialog open onOpenChange={() => setEditing(null)}>
          <DialogContent className="max-w-md" data-testid="lt-edit-dialog">
            <DialogHeader>
              <DialogTitle>Edit Leave Type</DialogTitle>
            </DialogHeader>
            <div className="space-y-3">
              <div className="space-y-1">
                <Label>Name</Label>
                <Input value={editing.name || ''} onChange={(e) => setEditing({ ...editing, name: e.target.value })}
                  data-testid="lt-edit-name" />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <Label>Default Quota</Label>
                  <Input type="number" min="0" value={editing.default_quota ?? 0}
                    onChange={(e) => setEditing({ ...editing, default_quota: Number(e.target.value) || 0 })}
                    data-testid="lt-edit-quota" />
                </div>
                <div className="space-y-1">
                  <Label>Active</Label>
                  <div className="pt-2">
                    <Switch checked={editing.is_active !== false}
                      onCheckedChange={(v) => setEditing({ ...editing, is_active: v })}
                      data-testid="lt-edit-active" />
                  </div>
                </div>
              </div>
              <div className="space-y-1">
                <Label>Description</Label>
                <Input value={editing.description || ''}
                  onChange={(e) => setEditing({ ...editing, description: e.target.value })}
                  data-testid="lt-edit-desc" />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <Button variant="outline" onClick={() => setEditing(null)} data-testid="lt-edit-cancel">Cancel</Button>
                <Button onClick={submitEdit} className="bg-[#DC2626] hover:bg-[#B91C1C] text-white" data-testid="lt-edit-save">
                  Save
                </Button>
              </div>
            </div>
          </DialogContent>
        </Dialog>
      )}
    </Card>
  );
}

export default LeaveTypeManagement;

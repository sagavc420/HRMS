import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Badge } from '../components/ui/badge';
import { Checkbox } from '../components/ui/checkbox';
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
  Users, RefreshCw, Pencil, Trash2, Search, Loader2, Filter, ShieldAlert, Building2
} from 'lucide-react';
import { toast } from 'sonner';
import { API_BASE as API } from '../lib/apiBase';

const headers = () => {
  const t = localStorage.getItem('hrms-token');
  return t ? { Authorization: `Bearer ${t}` } : {};
};
const jheaders = () => ({ 'Content-Type': 'application/json', ...headers() });

const SENTINEL = '__keep__'; // means "no change" in bulk-edit selects

export default function MasterDirectory() {
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(false);
  const [meta, setMeta] = useState({ departments: [], designations: [], categories: [], appointment_types: [], roles: [], entities: [] });

  // Filters
  const [search, setSearch] = useState('');
  const [filterEntity, setFilterEntity] = useState('all');
  const [filterDept, setFilterDept] = useState('all');
  const [filterRole, setFilterRole] = useState('all');
  const [filterStatus, setFilterStatus] = useState('active');

  // Selection
  const [selected, setSelected] = useState(new Set());

  // Edit dialog
  const [editRow, setEditRow] = useState(null);
  const [editForm, setEditForm] = useState({});
  const [saving, setSaving] = useState(false);

  // Bulk dialog
  const [bulkOpen, setBulkOpen] = useState(false);
  const [bulkForm, setBulkForm] = useState({
    entity_id: SENTINEL, department: SENTINEL, designation: SENTINEL, category: SENTINEL,
    appointment_type: SENTINEL, role: SENTINEL, is_active: SENTINEL,
  });

  // Delete dialog
  const [deleteRow, setDeleteRow] = useState(null);
  const [deleteHard, setDeleteHard] = useState(false);
  const [deleteHistory, setDeleteHistory] = useState(false);
  const [deleting, setDeleting] = useState(false);

  // Bulk delete dialog
  const [bulkDeleteOpen, setBulkDeleteOpen] = useState(false);
  const [bulkDeleteHard, setBulkDeleteHard] = useState(false);
  const [bulkDeleteHistory, setBulkDeleteHistory] = useState(false);

  const fetchRows = useCallback(async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams();
      if (search) qs.set('search', search);
      if (filterEntity !== 'all') qs.set('entity_id', filterEntity);
      if (filterDept !== 'all') qs.set('department', filterDept);
      if (filterRole !== 'all') qs.set('role', filterRole);
      if (filterStatus !== 'all') qs.set('status', filterStatus);
      const res = await fetch(`${API}/api/admin/master-directory?${qs.toString()}`, { headers: headers() });
      if (!res.ok) throw new Error('Load failed');
      const data = await res.json();
      setRows(data.rows || []);
    } catch (e) {
      toast.error(e.message || 'Failed to load directory');
    } finally {
      setLoading(false);
    }
  }, [search, filterEntity, filterDept, filterRole, filterStatus]);

  const fetchMeta = useCallback(async () => {
    try {
      const res = await fetch(`${API}/api/admin/master-directory/meta`, { headers: headers() });
      if (res.ok) setMeta(await res.json());
    } catch (e) { /* ignore */ }
  }, []);

  useEffect(() => { fetchMeta(); }, [fetchMeta]);
  useEffect(() => { fetchRows(); }, [fetchRows]);

  const allSelected = rows.length > 0 && rows.every((r) => selected.has(r.employee_id));
  const toggleAll = () => {
    if (allSelected) setSelected(new Set());
    else setSelected(new Set(rows.map((r) => r.employee_id)));
  };
  const toggleOne = (id) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const openEdit = (row) => {
    setEditRow(row);
    setEditForm({
      first_name: row.first_name || '',
      last_name: row.last_name || '',
      email: row.email || '',
      phone: row.phone || '',
      department: row.department || '',
      designation: row.designation || '',
      category: row.category || '',
      appointment_type: row.appointment_type || '',
      entity_id: row.entity_id || '',
      role: row.role || 'employee',
      is_active: row.is_active !== false,
    });
  };

  const submitEdit = async () => {
    if (!editRow) return;
    setSaving(true);
    try {
      const res = await fetch(`${API}/api/admin/master-directory/${editRow.employee_id}`, {
        method: 'PUT', headers: jheaders(), body: JSON.stringify(editForm),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Save failed');
      toast.success('Employee updated everywhere');
      setEditRow(null);
      await fetchRows();
    } catch (e) {
      toast.error(e.message || 'Save failed');
    } finally {
      setSaving(false);
    }
  };

  const submitBulk = async () => {
    const changes = {};
    Object.entries(bulkForm).forEach(([k, v]) => {
      if (v !== SENTINEL && v !== '' && v !== undefined && v !== null) {
        changes[k] = (k === 'is_active') ? (v === 'true') : v;
      }
    });
    if (Object.keys(changes).length === 0) { toast.error('Pick at least one field to change'); return; }
    if (selected.size === 0) { toast.error('Select rows first'); return; }
    setSaving(true);
    try {
      const res = await fetch(`${API}/api/admin/master-directory/bulk-update`, {
        method: 'POST', headers: jheaders(),
        body: JSON.stringify({ employee_ids: Array.from(selected), changes }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Bulk update failed');
      toast.success(`Updated ${data.updated} employees`);
      setBulkOpen(false);
      setSelected(new Set());
      await fetchRows();
    } catch (e) {
      toast.error(e.message || 'Bulk update failed');
    } finally {
      setSaving(false);
    }
  };

  const submitDelete = async () => {
    if (!deleteRow) return;
    setDeleting(true);
    try {
      const qs = new URLSearchParams();
      if (deleteHard) qs.set('hard', 'true');
      if (deleteHard && deleteHistory) qs.set('delete_history', 'true');
      const res = await fetch(`${API}/api/admin/master-directory/${deleteRow.employee_id}?${qs.toString()}`, {
        method: 'DELETE', headers: headers(),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Delete failed');
      toast.success(deleteHard ? 'Employee permanently deleted' : 'Employee deactivated');
      setDeleteRow(null);
      setDeleteHard(false); setDeleteHistory(false);
      await fetchRows();
    } catch (e) {
      toast.error(e.message || 'Delete failed');
    } finally {
      setDeleting(false);
    }
  };

  const submitBulkDelete = async () => {
    if (selected.size === 0) { toast.error('Select rows first'); return; }
    setDeleting(true);
    try {
      const res = await fetch(`${API}/api/admin/master-directory/bulk-delete`, {
        method: 'POST', headers: jheaders(),
        body: JSON.stringify({ employee_ids: Array.from(selected), hard: bulkDeleteHard, delete_history: bulkDeleteHard && bulkDeleteHistory }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Bulk delete failed');
      toast.success(`${bulkDeleteHard ? 'Deleted' : 'Deactivated'} ${data.count} employees`);
      setBulkDeleteOpen(false);
      setBulkDeleteHard(false); setBulkDeleteHistory(false);
      setSelected(new Set());
      await fetchRows();
    } catch (e) {
      toast.error(e.message || 'Bulk delete failed');
    } finally {
      setDeleting(false);
    }
  };

  const stats = useMemo(() => {
    const total = rows.length;
    const active = rows.filter((r) => r.is_active).length;
    const byEntity = {};
    rows.forEach((r) => { const k = r.entity_name || '—'; byEntity[k] = (byEntity[k] || 0) + 1; });
    return { total, active, entities: Object.keys(byEntity).length, byEntity };
  }, [rows]);

  return (
    <div className="space-y-4" data-testid="master-directory-page">
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-lg">
            <Users className="h-5 w-5 text-blue-600" /> Master Employee Directory
          </CardTitle>
          <p className="text-xs text-slate-500">
            Single source of truth across <strong>{stats.entities}</strong> institutes / branches. Every change here auto-syncs to Users, Attendance, Leaves, Payroll &amp; Recruitment.
          </p>
        </CardHeader>
        <CardContent>
          {/* Filters */}
          <div className="flex flex-wrap items-end gap-2 mb-3">
            <div className="flex-1 min-w-[200px]">
              <Label className="text-xs">Search</Label>
              <div className="relative">
                <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
                <Input className="pl-8" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Name / email / employee id / designation" data-testid="md-search" />
              </div>
            </div>
            <div className="min-w-[180px]">
              <Label className="text-xs">Institute / Branch</Label>
              <Select value={filterEntity} onValueChange={setFilterEntity}>
                <SelectTrigger data-testid="md-filter-entity"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All</SelectItem>
                  {meta.entities.map((e) => (
                    <SelectItem key={e.entity_id} value={e.entity_id}>
                      {'\u00A0\u00A0'.repeat(Math.max(0, (e.level || 0)))}{e.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="min-w-[160px]">
              <Label className="text-xs">Department</Label>
              <Select value={filterDept} onValueChange={setFilterDept}>
                <SelectTrigger data-testid="md-filter-dept"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All</SelectItem>
                  {meta.departments.map((d) => <SelectItem key={d} value={d}>{d}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="min-w-[140px]">
              <Label className="text-xs">Role</Label>
              <Select value={filterRole} onValueChange={setFilterRole}>
                <SelectTrigger data-testid="md-filter-role"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All</SelectItem>
                  {meta.roles.map((r) => <SelectItem key={r} value={r}>{r}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="min-w-[120px]">
              <Label className="text-xs">Status</Label>
              <Select value={filterStatus} onValueChange={setFilterStatus}>
                <SelectTrigger data-testid="md-filter-status"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="active">Active</SelectItem>
                  <SelectItem value="inactive">Inactive</SelectItem>
                  <SelectItem value="all">All</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <Button variant="outline" onClick={fetchRows} disabled={loading} data-testid="md-refresh">
              <RefreshCw className={`h-4 w-4 mr-1.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
            </Button>
          </div>

          {/* Bulk action bar */}
          {selected.size > 0 ? (
            <div className="flex items-center gap-2 p-2 mb-2 bg-blue-50 dark:bg-blue-950 border border-blue-200 rounded" data-testid="md-bulk-bar">
              <span className="text-sm font-medium">{selected.size} selected</span>
              <Button size="sm" variant="outline" onClick={() => setBulkOpen(true)} data-testid="md-bulk-edit-btn">
                <Pencil className="h-3 w-3 mr-1" /> Bulk Edit
              </Button>
              <Button size="sm" variant="outline" className="text-red-700 border-red-300" onClick={() => setBulkDeleteOpen(true)} data-testid="md-bulk-delete-btn">
                <Trash2 className="h-3 w-3 mr-1" /> Bulk Delete
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>Clear</Button>
            </div>
          ) : null}

          {/* Table */}
          <div className="border rounded-md overflow-x-auto">
            <Table data-testid="md-table">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[40px]">
                    <Checkbox checked={allSelected} onCheckedChange={toggleAll} data-testid="md-select-all" />
                  </TableHead>
                  <TableHead>Name</TableHead>
                  <TableHead>Email</TableHead>
                  <TableHead>Entity</TableHead>
                  <TableHead>Department</TableHead>
                  <TableHead>Designation</TableHead>
                  <TableHead>Role</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="text-right">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {loading ? (
                  <TableRow><TableCell colSpan={9} className="text-center py-8 text-slate-400">
                    <Loader2 className="h-5 w-5 animate-spin inline-block mr-1" /> Loading…
                  </TableCell></TableRow>
                ) : rows.length === 0 ? (
                  <TableRow><TableCell colSpan={9} className="text-center py-6 text-slate-400">No employees match the filters</TableCell></TableRow>
                ) : rows.map((r) => (
                  <TableRow key={r.employee_id} data-testid={`md-row-${r.employee_id}`} className={!r.is_active ? 'opacity-60' : ''}>
                    <TableCell>
                      <Checkbox checked={selected.has(r.employee_id)} onCheckedChange={() => toggleOne(r.employee_id)} data-testid={`md-select-${r.employee_id}`} />
                    </TableCell>
                    <TableCell className="font-medium">{r.first_name} {r.last_name}<div className="text-[11px] text-slate-500">{r.employee_id}</div></TableCell>
                    <TableCell className="text-xs">{r.email}</TableCell>
                    <TableCell className="text-xs"><Building2 className="h-3 w-3 inline mr-1 text-slate-400" />{r.entity_name || '—'}</TableCell>
                    <TableCell>{r.department || '—'}</TableCell>
                    <TableCell>{r.designation || '—'}</TableCell>
                    <TableCell><Badge variant="outline" className="text-xs">{r.role}</Badge></TableCell>
                    <TableCell>
                      {r.is_active ? <Badge className="bg-emerald-100 text-emerald-800 text-xs">Active</Badge> : <Badge className="bg-slate-200 text-slate-700 text-xs">Inactive</Badge>}
                    </TableCell>
                    <TableCell className="text-right">
                      <Button size="sm" variant="ghost" onClick={() => openEdit(r)} data-testid={`md-edit-${r.employee_id}`}>
                        <Pencil className="h-3.5 w-3.5" />
                      </Button>
                      <Button size="sm" variant="ghost" className="text-red-600" onClick={() => { setDeleteRow(r); setDeleteHard(false); setDeleteHistory(false); }} data-testid={`md-delete-${r.employee_id}`}>
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <div className="mt-2 text-xs text-slate-500">
            Showing {rows.length} of {stats.total} ({stats.active} active)
          </div>
        </CardContent>
      </Card>

      {/* Single-row edit dialog */}
      <Dialog open={!!editRow} onOpenChange={(o) => { if (!o) setEditRow(null); }}>
        <DialogContent className="max-w-xl" data-testid="md-edit-dialog">
          <DialogHeader>
            <DialogTitle>Edit Employee</DialogTitle>
            <DialogDescription>{editRow?.email} — changes will auto-sync to Users, Attendance, Leaves, Payroll, Recruitment.</DialogDescription>
          </DialogHeader>
          <div className="grid grid-cols-2 gap-3">
            <div><Label>First Name</Label><Input value={editForm.first_name || ''} onChange={(e) => setEditForm((f) => ({ ...f, first_name: e.target.value }))} data-testid="md-edit-fname" /></div>
            <div><Label>Last Name</Label><Input value={editForm.last_name || ''} onChange={(e) => setEditForm((f) => ({ ...f, last_name: e.target.value }))} data-testid="md-edit-lname" /></div>
            <div><Label>Email</Label><Input value={editForm.email || ''} onChange={(e) => setEditForm((f) => ({ ...f, email: e.target.value }))} data-testid="md-edit-email" /></div>
            <div><Label>Phone</Label><Input value={editForm.phone || ''} onChange={(e) => setEditForm((f) => ({ ...f, phone: e.target.value }))} data-testid="md-edit-phone" /></div>
            <div>
              <Label>Department</Label>
              <Input list="md-edit-dept-options" value={editForm.department || ''} onChange={(e) => setEditForm((f) => ({ ...f, department: e.target.value }))} data-testid="md-edit-dept" />
              <datalist id="md-edit-dept-options">{meta.departments.map((d) => <option key={d} value={d} />)}</datalist>
            </div>
            <div>
              <Label>Designation</Label>
              <Input list="md-edit-desig-options" value={editForm.designation || ''} onChange={(e) => setEditForm((f) => ({ ...f, designation: e.target.value }))} data-testid="md-edit-desig" />
              <datalist id="md-edit-desig-options">{meta.designations.map((d) => <option key={d} value={d} />)}</datalist>
            </div>
            <div>
              <Label>Category</Label>
              <Select value={editForm.category || 'Teaching'} onValueChange={(v) => setEditForm((f) => ({ ...f, category: v }))}>
                <SelectTrigger data-testid="md-edit-category"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {(meta.categories.length ? meta.categories : ['Teaching', 'Non-Teaching', 'Technical', 'Admin']).map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Appointment Type</Label>
              <Select value={editForm.appointment_type || 'Permanent'} onValueChange={(v) => setEditForm((f) => ({ ...f, appointment_type: v }))}>
                <SelectTrigger data-testid="md-edit-appt"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {(meta.appointment_types.length ? meta.appointment_types : ['Permanent', 'Contract', 'Visiting', 'Probation']).map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Institute / Branch</Label>
              <Select value={editForm.entity_id || ''} onValueChange={(v) => setEditForm((f) => ({ ...f, entity_id: v }))}>
                <SelectTrigger data-testid="md-edit-entity"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {meta.entities.map((e) => (
                    <SelectItem key={e.entity_id} value={e.entity_id}>
                      {'\u00A0\u00A0'.repeat(Math.max(0, (e.level || 0)))}{e.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Role</Label>
              <Select value={editForm.role || 'employee'} onValueChange={(v) => setEditForm((f) => ({ ...f, role: v }))}>
                <SelectTrigger data-testid="md-edit-role"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {(meta.roles.length ? meta.roles : ['employee', 'hod', 'principal', 'director', 'hr', 'admin', 'branch_admin', 'super_admin']).map((r) => <SelectItem key={r} value={r}>{r}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="col-span-2 flex items-center gap-2">
              <Checkbox checked={!!editForm.is_active} onCheckedChange={(v) => setEditForm((f) => ({ ...f, is_active: !!v }))} data-testid="md-edit-active" />
              <Label className="m-0">Active</Label>
            </div>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setEditRow(null)}>Cancel</Button>
            <Button onClick={submitEdit} disabled={saving} data-testid="md-edit-save">
              {saving ? <Loader2 className="h-4 w-4 mr-1 animate-spin" /> : null} Save &amp; Sync Everywhere
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Bulk-edit dialog */}
      <Dialog open={bulkOpen} onOpenChange={setBulkOpen}>
        <DialogContent className="max-w-lg" data-testid="md-bulk-dialog">
          <DialogHeader>
            <DialogTitle>Bulk Edit ({selected.size} employees)</DialogTitle>
            <DialogDescription>Leave fields as &ldquo;— keep —&rdquo; to skip. Selected changes apply to every row.</DialogDescription>
          </DialogHeader>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <Label>Institute / Branch</Label>
              <Select value={bulkForm.entity_id} onValueChange={(v) => setBulkForm((f) => ({ ...f, entity_id: v }))}>
                <SelectTrigger data-testid="md-bulk-entity"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={SENTINEL}>— keep —</SelectItem>
                  {meta.entities.map((e) => <SelectItem key={e.entity_id} value={e.entity_id}>{e.name}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Department</Label>
              <Select value={bulkForm.department} onValueChange={(v) => setBulkForm((f) => ({ ...f, department: v }))}>
                <SelectTrigger data-testid="md-bulk-dept"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={SENTINEL}>— keep —</SelectItem>
                  {meta.departments.map((d) => <SelectItem key={d} value={d}>{d}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Designation</Label>
              <Select value={bulkForm.designation} onValueChange={(v) => setBulkForm((f) => ({ ...f, designation: v }))}>
                <SelectTrigger data-testid="md-bulk-desig"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={SENTINEL}>— keep —</SelectItem>
                  {meta.designations.map((d) => <SelectItem key={d} value={d}>{d}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Category</Label>
              <Select value={bulkForm.category} onValueChange={(v) => setBulkForm((f) => ({ ...f, category: v }))}>
                <SelectTrigger data-testid="md-bulk-category"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={SENTINEL}>— keep —</SelectItem>
                  {(meta.categories.length ? meta.categories : ['Teaching', 'Non-Teaching', 'Technical', 'Admin']).map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Appointment Type</Label>
              <Select value={bulkForm.appointment_type} onValueChange={(v) => setBulkForm((f) => ({ ...f, appointment_type: v }))}>
                <SelectTrigger data-testid="md-bulk-appt"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={SENTINEL}>— keep —</SelectItem>
                  {(meta.appointment_types.length ? meta.appointment_types : ['Permanent', 'Contract', 'Visiting', 'Probation']).map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Role</Label>
              <Select value={bulkForm.role} onValueChange={(v) => setBulkForm((f) => ({ ...f, role: v }))}>
                <SelectTrigger data-testid="md-bulk-role"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={SENTINEL}>— keep —</SelectItem>
                  {(meta.roles.length ? meta.roles : ['employee', 'hod', 'principal', 'director', 'hr', 'admin', 'branch_admin']).map((r) => <SelectItem key={r} value={r}>{r}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="col-span-2">
              <Label>Active Status</Label>
              <Select value={bulkForm.is_active} onValueChange={(v) => setBulkForm((f) => ({ ...f, is_active: v }))}>
                <SelectTrigger data-testid="md-bulk-active"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={SENTINEL}>— keep —</SelectItem>
                  <SelectItem value="true">Active</SelectItem>
                  <SelectItem value="false">Inactive</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setBulkOpen(false)}>Cancel</Button>
            <Button onClick={submitBulk} disabled={saving} data-testid="md-bulk-save">
              {saving ? <Loader2 className="h-4 w-4 mr-1 animate-spin" /> : null} Apply to {selected.size}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete dialog */}
      <Dialog open={!!deleteRow} onOpenChange={(o) => { if (!o) setDeleteRow(null); }}>
        <DialogContent className="max-w-md" data-testid="md-delete-dialog">
          <DialogHeader>
            <DialogTitle className="text-red-700 flex items-center gap-2"><ShieldAlert className="h-5 w-5" /> Delete Employee</DialogTitle>
            <DialogDescription>{deleteRow?.first_name} {deleteRow?.last_name} · {deleteRow?.email}</DialogDescription>
          </DialogHeader>
          <div className="space-y-2 text-sm">
            <label className="flex items-start gap-2">
              <Checkbox checked={deleteHard} onCheckedChange={(v) => setDeleteHard(!!v)} data-testid="md-delete-hard" />
              <span><strong>Hard delete</strong> (removes user + employee documents permanently). Unchecked = soft delete (just deactivates, reversible).</span>
            </label>
            {deleteHard ? (
              <label className="flex items-start gap-2 pl-6">
                <Checkbox checked={deleteHistory} onCheckedChange={(v) => setDeleteHistory(!!v)} data-testid="md-delete-history" />
                <span>Also delete history — attendance, leaves, leave balances, payroll. <strong className="text-red-700">Cannot be undone.</strong></span>
              </label>
            ) : null}
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setDeleteRow(null)}>Cancel</Button>
            <Button variant="destructive" onClick={submitDelete} disabled={deleting} data-testid="md-delete-confirm">
              {deleting ? <Loader2 className="h-4 w-4 mr-1 animate-spin" /> : <Trash2 className="h-4 w-4 mr-1" />}
              {deleteHard ? (deleteHistory ? 'Delete with history' : 'Delete') : 'Deactivate'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Bulk delete dialog */}
      <Dialog open={bulkDeleteOpen} onOpenChange={setBulkDeleteOpen}>
        <DialogContent className="max-w-md" data-testid="md-bulk-delete-dialog">
          <DialogHeader>
            <DialogTitle className="text-red-700 flex items-center gap-2"><ShieldAlert className="h-5 w-5" /> Bulk Delete ({selected.size} employees)</DialogTitle>
          </DialogHeader>
          <div className="space-y-2 text-sm">
            <label className="flex items-start gap-2">
              <Checkbox checked={bulkDeleteHard} onCheckedChange={(v) => setBulkDeleteHard(!!v)} data-testid="md-bulk-delete-hard" />
              <span><strong>Hard delete</strong> all {selected.size} (irreversible). Unchecked = soft delete (deactivate).</span>
            </label>
            {bulkDeleteHard ? (
              <label className="flex items-start gap-2 pl-6">
                <Checkbox checked={bulkDeleteHistory} onCheckedChange={(v) => setBulkDeleteHistory(!!v)} data-testid="md-bulk-delete-history" />
                <span>Also delete history (attendance, leaves, payroll). <strong className="text-red-700">Cannot be undone.</strong></span>
              </label>
            ) : null}
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setBulkDeleteOpen(false)}>Cancel</Button>
            <Button variant="destructive" onClick={submitBulkDelete} disabled={deleting} data-testid="md-bulk-delete-confirm">
              {deleting ? <Loader2 className="h-4 w-4 mr-1 animate-spin" /> : <Trash2 className="h-4 w-4 mr-1" />}
              {bulkDeleteHard ? 'Delete all' : 'Deactivate all'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

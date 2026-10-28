import React, { useEffect, useState, useCallback } from 'react';
import { API_BASE as API_URL } from '../lib/apiBase';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Switch } from '../components/ui/switch';
import { Badge } from '../components/ui/badge';
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter
} from '../components/ui/dialog';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue
} from '../components/ui/select';
import { MultiSelect } from '../components/MultiSelect';
import { toast } from 'sonner';
import {
  Plus, Trash2, Pencil, ArrowUp, ArrowDown, Table2, Users, Loader2, GripVertical, Save, Eye
} from 'lucide-react';

const getHeaders = () => {
  const token = localStorage.getItem('hrms-token');
  return token ? { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' } : { 'Content-Type': 'application/json' };
};

const BUCKETS = [
  { value: 'earning', label: 'Earning' },
  { value: 'deduction', label: 'Deduction' },
  { value: 'info', label: 'Info (not added to totals)' },
];
const SOURCES = [
  { value: 'field', label: 'Built-in field' },
  { value: 'formula', label: 'Percentage formula' },
  { value: 'fixed', label: 'Fixed amount (per employee)' },
  { value: 'manual', label: 'Manual entry (per employee)' },
];

const blankHead = () => ({
  label: '', bucket: 'earning', source_type: 'field', field_key: '',
  formula_base: 'gross_earned', formula_percent: 0, default_amount: 0, prorate: false,
});

export default function SalaryTemplates() {
  const [templates, setTemplates] = useState([]);
  const [meta, setMeta] = useState({ fields: [], formula_bases: [], appointment_types: [] });
  const [loading, setLoading] = useState(true);

  // builder dialog
  const [editing, setEditing] = useState(null);           // template being edited (or new)
  const [form, setForm] = useState(null);                 // { name, description, appointment_types, heads[], is_active }
  const [saving, setSaving] = useState(false);

  // per-employee amounts dialog
  const [valuesFor, setValuesFor] = useState(null);       // template
  const [gridHeads, setGridHeads] = useState([]);
  const [gridRows, setGridRows] = useState([]);
  const [gridLoading, setGridLoading] = useState(false);
  const [gridSaving, setGridSaving] = useState(false);

  // preview dialog
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewData, setPreviewData] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewTitle, setPreviewTitle] = useState('');

  const cleanedHeads = (heads) => heads.map(h => ({
    ...h,
    formula_percent: h.formula_percent === '' || h.formula_percent == null ? 0 : (parseFloat(h.formula_percent) || 0),
    default_amount: h.default_amount === '' || h.default_amount == null ? 0 : (parseFloat(h.default_amount) || 0),
  }));

  const doPreview = async (heads, title) => {
    const list = (heads || []).filter(h => (h.label || '').trim());
    if (!list.length) { toast.error('Add at least one column to preview'); return; }
    setPreviewTitle(title || 'Salary Sheet Preview');
    setPreviewOpen(true); setPreviewData(null); setPreviewLoading(true);
    try {
      const res = await fetch(`${API_URL}/api/salary-templates/preview`, {
        method: 'POST', headers: getHeaders(), credentials: 'include',
        body: JSON.stringify({ heads: cleanedHeads(list) }),
      });
      const d = await res.json();
      if (!res.ok) {
        const msg = Array.isArray(d.detail) ? (d.detail[0]?.msg || 'Invalid') : (d.detail || 'Preview failed');
        throw new Error(msg);
      }
      setPreviewData(d);
    } catch (e) { toast.error(e.message); setPreviewOpen(false); } finally { setPreviewLoading(false); }
  };

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [t, m] = await Promise.all([
        fetch(`${API_URL}/api/salary-templates`, { headers: getHeaders(), credentials: 'include' }).then(r => r.json()),
        fetch(`${API_URL}/api/salary-templates/meta`, { headers: getHeaders(), credentials: 'include' }).then(r => r.json()),
      ]);
      setTemplates(Array.isArray(t) ? t : []);
      setMeta(m && m.fields ? m : { fields: [], formula_bases: [], appointment_types: [] });
    } catch (e) {
      toast.error('Failed to load salary templates');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const openNew = () => {
    setEditing({ isNew: true });
    setForm({ name: '', description: '', appointment_types: [], heads: [blankHead()], is_active: true });
  };
  const openEdit = (t) => {
    setEditing(t);
    setForm({
      name: t.name || '', description: t.description || '',
      appointment_types: t.appointment_types || [],
      heads: (t.heads || []).map(h => ({ ...h })),
      is_active: t.is_active !== false,
    });
  };

  const setHead = (i, patch) => setForm(f => ({ ...f, heads: f.heads.map((h, idx) => idx === i ? { ...h, ...patch } : h) }));
  const addHead = () => setForm(f => ({ ...f, heads: [...f.heads, blankHead()] }));
  const removeHead = (i) => setForm(f => ({ ...f, heads: f.heads.filter((_, idx) => idx !== i) }));
  const moveHead = (i, dir) => setForm(f => {
    const j = i + dir;
    if (j < 0 || j >= f.heads.length) return f;
    const arr = [...f.heads];
    [arr[i], arr[j]] = [arr[j], arr[i]];
    return { ...f, heads: arr };
  });
  // When picking a built-in field, default the label + bucket from the catalog
  const pickField = (i, key) => {
    const fld = meta.fields.find(x => x.key === key);
    setHead(i, { field_key: key, bucket: fld?.bucket || 'earning', label: form.heads[i].label || fld?.label || '' });
  };

  const saveTemplate = async () => {
    if (!form.name.trim()) { toast.error('Template name is required'); return; }
    if (!form.appointment_types.length) { toast.error('Assign at least one appointment type'); return; }
    if (!form.heads.length) { toast.error('Add at least one column (head)'); return; }
    for (const h of form.heads) {
      if (!h.label.trim()) { toast.error('Every column needs a name'); return; }
      if (h.source_type === 'field' && !h.field_key) { toast.error(`Pick a field for "${h.label}"`); return; }
    }
    setSaving(true);
    try {
      const isNew = editing?.isNew;
      const url = isNew ? `${API_URL}/api/salary-templates` : `${API_URL}/api/salary-templates/${editing.template_id}`;
      const cleanHeads = form.heads.map(h => ({
        ...h,
        formula_percent: h.formula_percent === '' || h.formula_percent == null ? 0 : (parseFloat(h.formula_percent) || 0),
        default_amount: h.default_amount === '' || h.default_amount == null ? 0 : (parseFloat(h.default_amount) || 0),
      }));
      const res = await fetch(url, {
        method: isNew ? 'POST' : 'PUT', headers: getHeaders(), credentials: 'include',
        body: JSON.stringify({ ...form, heads: cleanHeads }),
      });
      const d = await res.json();
      if (!res.ok) {
        const msg = Array.isArray(d.detail) ? (d.detail[0]?.msg || 'Invalid input') : (d.detail || 'Save failed');
        throw new Error(msg);
      }
      toast.success(isNew ? 'Template created' : 'Template updated');
      setEditing(null); setForm(null);
      load();
    } catch (e) { toast.error(e.message); } finally { setSaving(false); }
  };

  const deleteTemplate = async (t) => {
    if (!window.confirm(`Delete template "${t.name}"? This cannot be undone. Existing payroll is not affected; unmapped staff fall back to the standard sheet.`)) return;
    try {
      const res = await fetch(`${API_URL}/api/salary-templates/${t.template_id}`, { method: 'DELETE', headers: getHeaders(), credentials: 'include' });
      const d = await res.json();
      if (!res.ok) throw new Error(d.detail || 'Delete failed');
      toast.success('Template deleted');
      load();
    } catch (e) { toast.error(e.message); }
  };

  const openValues = async (t) => {
    setValuesFor(t); setGridHeads([]); setGridRows([]); setGridLoading(true);
    try {
      const res = await fetch(`${API_URL}/api/salary-templates/${t.template_id}/employees`, { headers: getHeaders(), credentials: 'include' });
      const d = await res.json();
      if (!res.ok) throw new Error(d.detail || 'Failed to load staff');
      setGridHeads(d.heads || []);
      setGridRows((d.employees || []).map(e => ({ ...e, values: { ...(e.values || {}) } })));
    } catch (e) { toast.error(e.message); } finally { setGridLoading(false); }
  };
  const setGridValue = (empId, headId, val) =>
    setGridRows(rows => rows.map(r => r.employee_id === empId ? { ...r, values: { ...r.values, [headId]: val } } : r));

  const saveValues = async () => {
    setGridSaving(true);
    try {
      const payload = { values: {} };
      gridRows.forEach(r => {
        payload.values[r.employee_id] = {};
        gridHeads.forEach(h => {
          const v = r.values[h.head_id];
          if (v !== '' && v !== undefined && v !== null) payload.values[r.employee_id][h.head_id] = parseFloat(v) || 0;
        });
      });
      const res = await fetch(`${API_URL}/api/salary-templates/${valuesFor.template_id}/employee-values`, {
        method: 'PUT', headers: getHeaders(), credentials: 'include', body: JSON.stringify(payload),
      });
      const d = await res.json();
      if (!res.ok) throw new Error(d.detail || 'Save failed');
      toast.success(d.message || 'Saved');
      setValuesFor(null);
    } catch (e) { toast.error(e.message); } finally { setGridSaving(false); }
  };

  return (
    <div className="p-4 sm:p-6 max-w-6xl mx-auto" data-testid="salary-templates-page">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3 mb-6">
        <div>
          <h1 className="text-2xl font-bold text-slate-800 flex items-center gap-2">
            <Table2 className="w-6 h-6 text-emerald-600" /> Salary Sheet Templates
          </h1>
          <p className="text-sm text-slate-500 mt-1 max-w-2xl">
            Build a salary sheet layout per appointment type. Each template's columns decide how that
            type's salary statement looks when payroll is downloaded. Staff with no matching template
            use the standard SGI sheet.
          </p>
        </div>
        <Button className="bg-emerald-600 hover:bg-emerald-700 text-white" onClick={openNew} data-testid="new-template-btn">
          <Plus className="w-4 h-4 mr-1.5" /> New Template
        </Button>
      </div>

      {loading ? (
        <div className="flex items-center gap-2 text-slate-400 py-16 justify-center"><Loader2 className="w-5 h-5 animate-spin" /> Loading…</div>
      ) : templates.length === 0 ? (
        <div className="border-2 border-dashed rounded-xl p-12 text-center text-slate-400" data-testid="templates-empty">
          <Table2 className="w-10 h-10 mx-auto mb-3 opacity-40" />
          No templates yet. Create one, e.g. a <b>Gurumauli Services</b> sheet with its own heads.
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2" data-testid="templates-list">
          {templates.map(t => (
            <div key={t.template_id} className="rounded-xl border bg-white p-4 shadow-sm" data-testid={`template-card-${t.template_id}`}>
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="font-semibold text-slate-800">{t.name}</p>
                  {t.description ? <p className="text-xs text-slate-500 mt-0.5">{t.description}</p> : null}
                </div>
                {t.is_active === false && <Badge variant="outline" className="border-slate-300 text-slate-400">Inactive</Badge>}
              </div>
              <div className="flex flex-wrap gap-1 mt-3">
                {(t.appointment_types || []).length === 0
                  ? <span className="text-[11px] text-amber-600">No appointment type assigned</span>
                  : (t.appointment_types || []).map(a => (
                    <Badge key={a} variant="secondary" className="text-[11px]">{a}</Badge>
                  ))}
              </div>
              <p className="text-[11px] text-slate-400 mt-2">{(t.heads || []).length} column(s)</p>
              <div className="flex flex-wrap gap-2 mt-3">
                <Button size="sm" variant="outline" onClick={() => openEdit(t)} data-testid={`edit-template-${t.template_id}`}>
                  <Pencil className="w-3.5 h-3.5 mr-1" /> Edit columns
                </Button>
                <Button size="sm" variant="outline" onClick={() => doPreview(t.heads, t.name)} data-testid={`preview-template-${t.template_id}`}>
                  <Eye className="w-3.5 h-3.5 mr-1" /> Preview
                </Button>
                <Button size="sm" variant="outline" onClick={() => openValues(t)} data-testid={`values-template-${t.template_id}`}>
                  <Users className="w-3.5 h-3.5 mr-1" /> Per-employee amounts
                </Button>
                <Button size="sm" variant="ghost" className="text-red-600 hover:text-red-700" onClick={() => deleteTemplate(t)} data-testid={`delete-template-${t.template_id}`}>
                  <Trash2 className="w-3.5 h-3.5" />
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* ---------------- Builder dialog ---------------- */}
      <Dialog open={!!form} onOpenChange={(v) => { if (!v && !saving) { setForm(null); setEditing(null); } }}>
        <DialogContent className="max-w-4xl max-h-[92vh] overflow-y-auto" data-testid="template-builder-dialog">
          <DialogHeader>
            <DialogTitle>{editing?.isNew ? 'New Salary Template' : `Edit — ${editing?.name}`}</DialogTitle>
            <DialogDescription>Define the columns (heads) and which appointment types use this sheet.</DialogDescription>
          </DialogHeader>
          {form && (
            <div className="space-y-4">
              <div className="grid sm:grid-cols-2 gap-3">
                <div>
                  <Label>Template name *</Label>
                  <Input value={form.name} onChange={e => setForm(f => ({ ...f, name: e.target.value }))}
                    placeholder="e.g. Gurumauli Services" data-testid="template-name" />
                </div>
                <div>
                  <Label>Appointment type(s) *</Label>
                  <MultiSelect
                    options={meta.appointment_types}
                    selected={form.appointment_types}
                    onChange={(v) => setForm(f => ({ ...f, appointment_types: v }))}
                    placeholder="Assign appointment types"
                    allLabel="All appointment types"
                    testId="template-appt-types"
                    emptyText="No appointment types in master data"
                  />
                </div>
              </div>
              <div>
                <Label>Description</Label>
                <Input value={form.description} onChange={e => setForm(f => ({ ...f, description: e.target.value }))}
                  placeholder="Optional note" data-testid="template-description" />
              </div>
              <label className="flex items-center gap-2 text-sm cursor-pointer">
                <Switch checked={form.is_active} onCheckedChange={(v) => setForm(f => ({ ...f, is_active: v }))} data-testid="template-active" />
                Active (used when generating salary sheets)
              </label>

              <div className="border-t pt-3">
                <div className="flex items-center justify-between mb-2">
                  <h3 className="font-semibold text-sm text-slate-700">Columns (heads)</h3>
                  <Button size="sm" variant="outline" onClick={addHead} data-testid="add-head-btn">
                    <Plus className="w-3.5 h-3.5 mr-1" /> Add column
                  </Button>
                </div>
                <p className="text-[11px] text-slate-400 mb-3">GROSS, TOTAL DEDUCTION and NET PAYABLE columns are added automatically.</p>
                <div className="space-y-2">
                  {form.heads.map((h, i) => (
                    <div key={i} className="rounded-lg border bg-slate-50 p-3" data-testid={`head-row-${i}`}>
                      <div className="flex items-center gap-2 mb-2">
                        <GripVertical className="w-4 h-4 text-slate-300" />
                        <Input className="flex-1 bg-white" value={h.label} placeholder="Column name, e.g. Washing Allowance"
                          onChange={e => setHead(i, { label: e.target.value })} data-testid={`head-label-${i}`} />
                        <Button size="icon" variant="ghost" className="h-7 w-7" onClick={() => moveHead(i, -1)} data-testid={`head-up-${i}`}><ArrowUp className="w-3.5 h-3.5" /></Button>
                        <Button size="icon" variant="ghost" className="h-7 w-7" onClick={() => moveHead(i, 1)} data-testid={`head-down-${i}`}><ArrowDown className="w-3.5 h-3.5" /></Button>
                        <Button size="icon" variant="ghost" className="h-7 w-7 text-red-600" onClick={() => removeHead(i)} data-testid={`head-remove-${i}`}><Trash2 className="w-3.5 h-3.5" /></Button>
                      </div>
                      <div className="grid sm:grid-cols-3 gap-2">
                        <div>
                          <Label className="text-[11px] text-slate-500">Bucket</Label>
                          <Select value={h.bucket} onValueChange={(v) => setHead(i, { bucket: v })}>
                            <SelectTrigger className="bg-white h-9" data-testid={`head-bucket-${i}`}><SelectValue /></SelectTrigger>
                            <SelectContent>{BUCKETS.map(b => <SelectItem key={b.value} value={b.value}>{b.label}</SelectItem>)}</SelectContent>
                          </Select>
                        </div>
                        <div>
                          <Label className="text-[11px] text-slate-500">Value source</Label>
                          <Select value={h.source_type} onValueChange={(v) => setHead(i, { source_type: v })}>
                            <SelectTrigger className="bg-white h-9" data-testid={`head-source-${i}`}><SelectValue /></SelectTrigger>
                            <SelectContent>{SOURCES.map(s => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}</SelectContent>
                          </Select>
                        </div>
                        <div>
                          {h.source_type === 'field' && (
                            <>
                              <Label className="text-[11px] text-slate-500">Field</Label>
                              <Select value={h.field_key || ''} onValueChange={(v) => pickField(i, v)}>
                                <SelectTrigger className="bg-white h-9" data-testid={`head-field-${i}`}><SelectValue placeholder="Pick field" /></SelectTrigger>
                                <SelectContent>{meta.fields.map(f => <SelectItem key={f.key} value={f.key}>{f.label}</SelectItem>)}</SelectContent>
                              </Select>
                            </>
                          )}
                          {h.source_type === 'formula' && (
                            <div className="grid grid-cols-2 gap-1">
                              <div>
                                <Label className="text-[11px] text-slate-500">% of</Label>
                                <Select value={h.formula_base || 'gross_earned'} onValueChange={(v) => setHead(i, { formula_base: v })}>
                                  <SelectTrigger className="bg-white h-9" data-testid={`head-base-${i}`}><SelectValue /></SelectTrigger>
                                  <SelectContent>{meta.formula_bases.map(b => <SelectItem key={b.key} value={b.key}>{b.label}</SelectItem>)}</SelectContent>
                                </Select>
                              </div>
                              <div>
                                <Label className="text-[11px] text-slate-500">Percent</Label>
                                <Input type="number" step="0.01" className="bg-white h-9" value={h.formula_percent}
                                  onChange={e => setHead(i, { formula_percent: e.target.value })} data-testid={`head-percent-${i}`} />
                              </div>
                            </div>
                          )}
                          {(h.source_type === 'fixed' || h.source_type === 'manual') && (
                            <>
                              <Label className="text-[11px] text-slate-500">Default amount</Label>
                              <Input type="number" step="1" className="bg-white h-9" value={h.default_amount}
                                onChange={e => setHead(i, { default_amount: e.target.value })} data-testid={`head-default-${i}`} />
                            </>
                          )}
                        </div>
                      </div>
                      {(h.source_type === 'fixed' || h.source_type === 'manual') && h.bucket === 'earning' && (
                        <label className="flex items-center gap-2 text-[11px] text-slate-500 mt-2 cursor-pointer">
                          <Switch checked={!!h.prorate} onCheckedChange={(v) => setHead(i, { prorate: v })} data-testid={`head-prorate-${i}`} />
                          Prorate by present / payable days
                        </label>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
          <DialogFooter>
            <Button variant="ghost" onClick={() => { setForm(null); setEditing(null); }} disabled={saving}>Cancel</Button>
            <Button variant="outline" onClick={() => doPreview(form.heads, form.name || 'Salary Sheet Preview')} disabled={saving} data-testid="preview-builder-btn">
              <Eye className="w-4 h-4 mr-1.5" /> Preview
            </Button>
            <Button className="bg-emerald-600 hover:bg-emerald-700 text-white" onClick={saveTemplate} disabled={saving} data-testid="save-template-btn">
              {saving ? <Loader2 className="w-4 h-4 mr-1.5 animate-spin" /> : <Save className="w-4 h-4 mr-1.5" />} Save Template
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ---------------- Per-employee amounts dialog ---------------- */}
      <Dialog open={!!valuesFor} onOpenChange={(v) => { if (!v && !gridSaving) setValuesFor(null); }}>
        <DialogContent className="max-w-4xl max-h-[92vh] overflow-y-auto" data-testid="template-values-dialog">
          <DialogHeader>
            <DialogTitle>Per-employee amounts — {valuesFor?.name}</DialogTitle>
            <DialogDescription>Enter the fixed/manual amounts for each staff member. Field &amp; formula columns compute automatically and are not shown here.</DialogDescription>
          </DialogHeader>
          {gridLoading ? (
            <div className="flex items-center gap-2 text-slate-400 py-10 justify-center"><Loader2 className="w-5 h-5 animate-spin" /> Loading staff…</div>
          ) : gridHeads.length === 0 ? (
            <p className="text-sm text-slate-500 py-6 text-center">This template has no fixed/manual columns — nothing to enter per employee.</p>
          ) : gridRows.length === 0 ? (
            <p className="text-sm text-amber-600 py-6 text-center">No active staff match this template's appointment type(s) yet.</p>
          ) : (
            <div className="overflow-x-auto border rounded-lg">
              <table className="w-full text-sm" data-testid="values-grid">
                <thead>
                  <tr className="bg-slate-50 border-b">
                    <th className="text-left px-3 py-2 font-semibold sticky left-0 bg-slate-50">Employee</th>
                    {gridHeads.map(h => <th key={h.head_id} className="text-right px-3 py-2 font-semibold whitespace-nowrap">{h.label}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {gridRows.map(r => (
                    <tr key={r.employee_id} className="border-b hover:bg-slate-50">
                      <td className="px-3 py-1.5 sticky left-0 bg-white">
                        <span className="font-medium">{r.name}</span>
                        <span className="block text-[10px] text-slate-400">{r.designation}{r.department ? ` · ${r.department}` : ''}</span>
                      </td>
                      {gridHeads.map(h => (
                        <td key={h.head_id} className="px-2 py-1.5">
                          <Input type="number" step="1" className="h-8 w-28 text-right ml-auto"
                            value={r.values[h.head_id] ?? ''}
                            placeholder={String(h.default_amount ?? 0)}
                            onChange={e => setGridValue(r.employee_id, h.head_id, e.target.value)}
                            data-testid={`grid-${r.employee_id}-${h.head_id}`} />
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <DialogFooter>
            <Button variant="ghost" onClick={() => setValuesFor(null)} disabled={gridSaving}>Cancel</Button>
            {gridHeads.length > 0 && gridRows.length > 0 && (
              <Button className="bg-emerald-600 hover:bg-emerald-700 text-white" onClick={saveValues} disabled={gridSaving} data-testid="save-values-btn">
                {gridSaving ? <Loader2 className="w-4 h-4 mr-1.5 animate-spin" /> : <Save className="w-4 h-4 mr-1.5" />} Save Amounts
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {/* ---------------- Preview dialog (demo data) ---------------- */}
      <Dialog open={previewOpen} onOpenChange={(v) => { if (!v) { setPreviewOpen(false); setPreviewData(null); } }}>
        <DialogContent className="max-w-[95vw] lg:max-w-6xl max-h-[92vh] overflow-y-auto" data-testid="template-preview-dialog">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><Eye className="w-5 h-5 text-emerald-600" /> {previewTitle}</DialogTitle>
            <DialogDescription>Sample layout with 3 demo staff. GROSS, TOTAL DEDUCTION and NET are calculated automatically. Real figures come from payroll + the amounts you enter per employee.</DialogDescription>
          </DialogHeader>
          {previewLoading ? (
            <div className="flex items-center gap-2 text-slate-400 py-12 justify-center"><Loader2 className="w-5 h-5 animate-spin" /> Building preview…</div>
          ) : !previewData ? null : (() => {
            const info = previewData.columns.filter(c => c.bucket === 'info');
            const earns = previewData.columns.filter(c => c.bucket === 'earning');
            const deds = previewData.columns.filter(c => c.bucket === 'deduction');
            const money = (n) => Number(n || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
            const sumFor = (row, cols) => cols.reduce((s, c) => s + Number(row.values[c.head_id] || 0), 0);
            const totals = {};
            [...info, ...earns, ...deds].forEach(c => { totals[c.head_id] = previewData.rows.reduce((s, r) => s + Number(r.values[c.head_id] || 0), 0); });
            let gGross = 0, gDed = 0, gNet = 0;
            return (
              <div className="overflow-x-auto border rounded-lg" data-testid="preview-table-wrap">
                <table className="text-xs border-collapse" data-testid="preview-table">
                  <thead>
                    <tr className="bg-slate-100">
                      <th className="border px-2 py-1.5 font-semibold text-left sticky left-0 bg-slate-100" colSpan={3}>Employee</th>
                      {info.map(c => <th key={c.head_id} className="border px-2 py-1.5 font-semibold bg-slate-100">{c.label}</th>)}
                      {earns.length > 0 && <th className="border px-2 py-1 font-bold bg-emerald-50 text-emerald-800" colSpan={earns.length + 1}>EARNINGS</th>}
                      {deds.length > 0 && <th className="border px-2 py-1 font-bold bg-rose-50 text-rose-800" colSpan={deds.length + 1}>DEDUCTIONS</th>}
                      <th className="border px-2 py-1 font-bold bg-slate-200">NET</th>
                    </tr>
                    <tr className="bg-slate-50">
                      <th className="border px-2 py-1.5 font-semibold text-left">#</th>
                      <th className="border px-2 py-1.5 font-semibold text-left">Name</th>
                      <th className="border px-2 py-1.5 font-semibold text-left">Designation</th>
                      {info.map(c => <th key={c.head_id} className="border px-2 py-1.5 whitespace-nowrap">{c.label}</th>)}
                      {earns.map(c => <th key={c.head_id} className="border px-2 py-1.5 whitespace-nowrap text-right">{c.label}</th>)}
                      {earns.length > 0 && <th className="border px-2 py-1.5 whitespace-nowrap text-right font-bold">GROSS</th>}
                      {deds.map(c => <th key={c.head_id} className="border px-2 py-1.5 whitespace-nowrap text-right">{c.label}</th>)}
                      {deds.length > 0 && <th className="border px-2 py-1.5 whitespace-nowrap text-right font-bold">TOTAL DED.</th>}
                      <th className="border px-2 py-1.5 whitespace-nowrap text-right font-bold">NET PAYABLE</th>
                    </tr>
                  </thead>
                  <tbody>
                    {previewData.rows.map((r, idx) => {
                      const gross = sumFor(r, earns), ded = sumFor(r, deds), net = gross - ded;
                      gGross += gross; gDed += ded; gNet += net;
                      return (
                        <tr key={idx} className="hover:bg-slate-50">
                          <td className="border px-2 py-1 text-center">{idx + 1}</td>
                          <td className="border px-2 py-1 whitespace-nowrap font-medium">{r.name}</td>
                          <td className="border px-2 py-1 whitespace-nowrap text-slate-500">{r.designation}</td>
                          {info.map(c => <td key={c.head_id} className="border px-2 py-1 text-center">{money(r.values[c.head_id])}</td>)}
                          {earns.map(c => <td key={c.head_id} className="border px-2 py-1 text-right">{money(r.values[c.head_id])}</td>)}
                          {earns.length > 0 && <td className="border px-2 py-1 text-right font-semibold bg-emerald-50/50">{money(gross)}</td>}
                          {deds.map(c => <td key={c.head_id} className="border px-2 py-1 text-right">{money(r.values[c.head_id])}</td>)}
                          {deds.length > 0 && <td className="border px-2 py-1 text-right font-semibold bg-rose-50/50">{money(ded)}</td>}
                          <td className="border px-2 py-1 text-right font-bold bg-slate-100">{money(net)}</td>
                        </tr>
                      );
                    })}
                    <tr className="bg-slate-100 font-bold">
                      <td className="border px-2 py-1 text-center" colSpan={3}>TOTAL</td>
                      {info.map(c => <td key={c.head_id} className="border px-2 py-1 text-center">—</td>)}
                      {earns.map(c => <td key={c.head_id} className="border px-2 py-1 text-right">{money(totals[c.head_id])}</td>)}
                      {earns.length > 0 && <td className="border px-2 py-1 text-right">{money(gGross)}</td>}
                      {deds.map(c => <td key={c.head_id} className="border px-2 py-1 text-right">{money(totals[c.head_id])}</td>)}
                      {deds.length > 0 && <td className="border px-2 py-1 text-right">{money(gDed)}</td>}
                      <td className="border px-2 py-1 text-right">{money(gNet)}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            );
          })()}
          <DialogFooter>
            <Button variant="outline" onClick={() => { setPreviewOpen(false); setPreviewData(null); }}>Close</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

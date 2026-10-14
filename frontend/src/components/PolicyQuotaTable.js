import { useState, useEffect, useCallback } from 'react';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from './ui/card';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Switch } from './ui/switch';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui/table';
import { Loader2, Save, Users } from 'lucide-react';
import { toast } from 'sonner';
import { safeJson } from '../lib/safeJson';

const API_URL = process.env.REACT_APP_BACKEND_URL;

const headers = () => {
  const t = localStorage.getItem('hrms-token');
  return { 'Content-Type': 'application/json', ...(t ? { Authorization: `Bearer ${t}` } : {}) };
};

/** One simple table: every leave type, applicable on/off + allotted days.
 *  Saving pushes the change to every staff member already on the policy. */
export const PolicyQuotaTable = () => {
  const [policies, setPolicies] = useState([]);
  const [policyId, setPolicyId] = useState('');
  const [types, setTypes] = useState([]);
  const [rows, setRows] = useState({});   // { leaveType: { on: bool, days: string } }
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [pr, cr] = await Promise.all([
        fetch(`${API_URL}/api/leave-policies`, { headers: headers(), credentials: 'include' }),
        fetch(`${API_URL}/api/constants`, { headers: headers(), credentials: 'include' }),
      ]);
      const pols = pr.ok ? await pr.json() : [];
      const consts = cr.ok ? await cr.json() : {};
      setPolicies(pols);
      setTypes(consts.leave_types || []);
      if (pols.length && !policyId) setPolicyId(pols[0].policy_id);
    } catch { toast.error('Could not load leave policies'); }
    finally { setLoading(false); }
  }, [policyId]);

  useEffect(() => { load(); }, [load]);

  const selected = policies.find(p => p.policy_id === policyId);

  useEffect(() => {
    if (!selected) return;
    const q = selected.leave_quotas || {};
    const hidden = new Set(selected.employee_hidden_types || []);
    const all = [...new Set([...(types || []), ...Object.keys(q)])];
    const next = {};
    all.forEach(t => {
      const v = q[t];
      next[t] = {
        days: v !== undefined ? String(v) : '0',
        visible: !hidden.has(t),
      };
    });
    setRows(next);
  }, [selected, types]);

  const save = async () => {
    const quotas = {};
    const hidden = [];
    Object.entries(rows).forEach(([t, r]) => {
      quotas[t] = parseFloat(r.days || 0) || 0;
      if (!r.visible) hidden.push(t);
    });
    setSaving(true);
    try {
      const res = await fetch(`${API_URL}/api/leave-policies/${policyId}`, {
        method: 'PUT', headers: headers(), credentials: 'include',
        body: JSON.stringify({ leave_quotas_replace: quotas, employee_hidden_types: hidden, propagate: true }),
      });
      const d = await safeJson(res);
      if (!res.ok) throw new Error(d.detail || 'Could not save the policy');
      toast.success(`Policy saved — applied to ${d.employees_updated ?? 0} staff member(s)`);
      load();
    } catch (e) { toast.error(e.message); }
    finally { setSaving(false); }
  };

  if (loading) return <div className="flex justify-center py-12"><Loader2 className="w-6 h-6 animate-spin text-slate-400" /></div>;

  return (
    <div className="space-y-4" data-testid="policy-quota-table">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Leave Allotment Table</CardTitle>
          <CardDescription>
            Set the allotted days for every leave type, and use "Show to Employees" to control which
            types appear on the employee's own Apply-Leave screen (HR can still apply hidden types on
            their behalf). Saving updates every staff member on this policy — used days are kept.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-col md:flex-row gap-3 md:items-end">
            <div className="flex-1 space-y-1.5">
              <Label className="text-xs">Leave Policy</Label>
              <Select value={policyId} onValueChange={setPolicyId}>
                <SelectTrigger data-testid="policy-select"><SelectValue placeholder="Select a policy" /></SelectTrigger>
                <SelectContent>
                  {policies.map(p => (
                    <SelectItem key={p.policy_id} value={p.policy_id}>
                      {p.name} — {p.appointment_type} ({p.staff_count ?? 0} staff)
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {selected && (
              <div className="flex items-center gap-2 text-sm text-slate-500">
                <Users className="w-4 h-4" />
                <span data-testid="policy-staff-count">{selected.staff_count ?? 0} staff on this policy</span>
              </div>
            )}
            <Button onClick={save} disabled={saving || !policyId} data-testid="policy-save-btn">
              {saving ? <Loader2 className="w-4 h-4 mr-1.5 animate-spin" /> : <Save className="w-4 h-4 mr-1.5" />}
              Save & Apply to All Staff
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Leave Type</TableHead>
                <TableHead className="text-center w-40">Show to Employees</TableHead>
                <TableHead className="text-center w-40">Allotted Days / Year</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {Object.keys(rows).sort().map(t => (
                <TableRow key={t} data-testid={`quota-row-${t.replace(/\s+/g, '-')}`}>
                  <TableCell className="text-sm font-medium">{t}</TableCell>
                  <TableCell className="text-center">
                    <div className="flex items-center justify-center gap-2">
                      <Switch checked={rows[t].visible}
                        onCheckedChange={(v) => setRows(r => ({ ...r, [t]: { ...r[t], visible: v } }))}
                        data-testid={`quota-visible-${t.replace(/\s+/g, '-')}`} />
                      <span className={`text-xs ${rows[t].visible ? 'text-emerald-600' : 'text-slate-400'}`}>
                        {rows[t].visible ? 'Visible' : 'Hidden'}
                      </span>
                    </div>
                  </TableCell>
                  <TableCell className="text-center">
                    <Input type="number" step="0.5" min="0" className="h-8 w-24 mx-auto text-center"
                      value={rows[t].days}
                      onChange={(e) => setRows(r => ({ ...r, [t]: { ...r[t], days: e.target.value } }))}
                      data-testid={`quota-days-${t.replace(/\s+/g, '-')}`} />
                  </TableCell>
                </TableRow>
              ))}
              {Object.keys(rows).length === 0 && (
                <TableRow><TableCell colSpan={3} className="text-center py-10 text-sm text-slate-500">Select a policy to edit its allotment</TableCell></TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
};

export default PolicyQuotaTable;

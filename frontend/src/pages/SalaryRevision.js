import React, { useState, useEffect, useCallback } from 'react';
import { useOutletContext } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Badge } from '../components/ui/badge';
import { Textarea } from '../components/ui/textarea';
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow
} from '../components/ui/table';
import {
  Dialog, DialogContent, DialogHeader, DialogTitle
} from '../components/ui/dialog';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue
} from '../components/ui/select';
import {
  IndianRupee, TrendingUp, Clock, CheckCircle, XCircle,
  Plus, Eye, Users, ArrowUpRight, ArrowDownRight,
  Search, Loader2, CalendarDays, FileText, Send
} from 'lucide-react';
import { toast } from 'sonner';

import { API_BASE as API_URL } from '../lib/apiBase';
const fmt = (amount) =>
  new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 }).format(amount || 0);

const h = () => {
  const token = localStorage.getItem('hrms-token');
  return token ? { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' } : { 'Content-Type': 'application/json' };
};

const STATUS_CONFIG = {
  pending: { label: 'Pending', color: 'bg-amber-100 text-amber-700', icon: Clock },
  approved: { label: 'Approved', color: 'bg-green-100 text-green-700', icon: CheckCircle },
  rejected: { label: 'Rejected', color: 'bg-red-100 text-red-700', icon: XCircle },
};

const SALARY_LABELS = {
  basic_salary: 'Basic Salary', gross_salary: 'Gross Salary', agp: 'AGP',
  da: 'DA', hra: 'HRA', cla: 'CLA', other_allowance: 'Other Allowance',
  provident_fund: 'Provident Fund', profession_tax: 'Profession Tax',
  bus: 'Bus', accommodation: 'Accommodation', tds: 'TDS',
  localmart: 'LocalMart', other_deduction: 'Other Deduction',
  pay_scale: 'Pay Scale', designation: 'Designation',
};

const EARNING_FIELDS = ['basic_salary', 'gross_salary', 'agp', 'da', 'hra', 'cla', 'other_allowance'];
const DEDUCTION_FIELDS = ['provident_fund', 'profession_tax', 'bus', 'accommodation', 'tds', 'localmart', 'other_deduction'];


/* ====================================================================
   PROPOSE DIALOG
   ==================================================================== */
function ProposeDialog({ open, onOpenChange, employees, entityId, onCreated }) {
  const [employeeId, setEmployeeId] = useState('');
  const [effectiveDate, setEffectiveDate] = useState('');
  const [reason, setReason] = useState('');
  const [changes, setChanges] = useState({});
  const [submitting, setSubmitting] = useState(false);
  const [selectedEmp, setSelectedEmp] = useState(null);

  useEffect(() => {
    if (!open) {
      setEmployeeId(''); setEffectiveDate(''); setReason(''); setChanges({}); setSelectedEmp(null);
    }
  }, [open]);

  useEffect(() => {
    if (employeeId) {
      const emp = employees.find(e => e.employee_id === employeeId);
      setSelectedEmp(emp || null);
      setChanges({});
    }
  }, [employeeId, employees]);

  const handleFieldChange = (field, value) => {
    const numVal = field === 'pay_scale' || field === 'designation' ? value : parseFloat(value) || 0;
    setChanges(prev => ({ ...prev, [field]: numVal }));
  };

  const removeField = (field) => {
    setChanges(prev => { const c = { ...prev }; delete c[field]; return c; });
  };

  const handleSubmit = async () => {
    if (!employeeId || !effectiveDate || !reason || Object.keys(changes).length === 0) {
      toast.error('Fill all required fields and propose at least one change');
      return;
    }
    setSubmitting(true);
    try {
      const res = await fetch(`${API_URL}/api/salary-revisions`, {
        method: 'POST', headers: h(), credentials: 'include',
        body: JSON.stringify({
          employee_id: employeeId, entity_id: entityId,
          effective_date: effectiveDate, reason, proposed_changes: changes,
        }),
      });
      if (!res.ok) { const e = await res.json(); throw new Error(e.detail || 'Failed'); }
      toast.success('Salary revision proposed');
      onOpenChange(false);
      onCreated();
    } catch (e) { toast.error(e.message); }
    finally { setSubmitting(false); }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-lg">
            <TrendingUp className="w-5 h-5 text-[#DC2626]" />
            Propose Salary Revision
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-5 pt-2">
          {/* Employee + Date + Reason */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <Label className="text-xs font-semibold text-slate-500 mb-1">Employee</Label>
              <Select value={employeeId} onValueChange={setEmployeeId}>
                <SelectTrigger data-testid="rev-employee-select"><SelectValue placeholder="Select employee" /></SelectTrigger>
                <SelectContent>
                  {employees.map(e => (
                    <SelectItem key={e.employee_id} value={e.employee_id}>
                      {e.first_name} {e.last_name} — {e.department}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label className="text-xs font-semibold text-slate-500 mb-1">Effective Date</Label>
              <Input type="date" value={effectiveDate} onChange={e => setEffectiveDate(e.target.value)}
                className="rounded-sm" data-testid="rev-effective-date" />
            </div>
          </div>
          <div>
            <Label className="text-xs font-semibold text-slate-500 mb-1">Reason</Label>
            <Textarea value={reason} onChange={e => setReason(e.target.value)}
              placeholder="Annual increment, promotion, policy change..."
              className="rounded-sm" rows={2} data-testid="rev-reason" />
          </div>

          {/* Current vs Proposed */}
          {selectedEmp && (
            <>
              <div>
                <p className="text-xs font-semibold text-slate-500 mb-2 uppercase tracking-wider">Earnings</p>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {EARNING_FIELDS.map(field => (
                    <div key={field} className="flex items-center gap-2">
                      <div className="flex-1">
                        <Label className="text-[11px] text-slate-400">{SALARY_LABELS[field]}</Label>
                        <div className="flex items-center gap-2">
                          <span className="text-xs text-slate-500 w-20 text-right font-mono">{fmt(selectedEmp[field] || 0)}</span>
                          <ArrowUpRight className="w-3 h-3 text-slate-300" />
                          <Input type="number" placeholder="New value"
                            value={changes[field] !== undefined ? changes[field] : ''}
                            onChange={e => handleFieldChange(field, e.target.value)}
                            className="h-8 text-sm rounded-sm flex-1" data-testid={`rev-field-${field}`} />
                          {changes[field] !== undefined && (
                            <button onClick={() => removeField(field)} className="text-slate-400 hover:text-red-500 text-xs">x</button>
                          )}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
              <div>
                <p className="text-xs font-semibold text-slate-500 mb-2 uppercase tracking-wider">Deductions</p>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {DEDUCTION_FIELDS.map(field => (
                    <div key={field} className="flex items-center gap-2">
                      <div className="flex-1">
                        <Label className="text-[11px] text-slate-400">{SALARY_LABELS[field]}</Label>
                        <div className="flex items-center gap-2">
                          <span className="text-xs text-slate-500 w-20 text-right font-mono">{fmt(selectedEmp[field] || 0)}</span>
                          <ArrowDownRight className="w-3 h-3 text-slate-300" />
                          <Input type="number" placeholder="New value"
                            value={changes[field] !== undefined ? changes[field] : ''}
                            onChange={e => handleFieldChange(field, e.target.value)}
                            className="h-8 text-sm rounded-sm flex-1" data-testid={`rev-field-${field}`} />
                          {changes[field] !== undefined && (
                            <button onClick={() => removeField(field)} className="text-slate-400 hover:text-red-500 text-xs">x</button>
                          )}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Summary */}
              {Object.keys(changes).length > 0 && (
                <Card className="border-[#DC2626]/20 bg-red-50/30">
                  <CardContent className="p-3">
                    <p className="text-xs font-semibold text-[#DC2626] mb-2">Revision Summary</p>
                    {Object.entries(changes).map(([k, v]) => (
                      <div key={k} className="flex justify-between text-sm py-0.5">
                        <span className="text-slate-600">{SALARY_LABELS[k]}</span>
                        <span>
                          <span className="text-slate-400 line-through mr-2">{typeof selectedEmp[k] === 'number' ? fmt(selectedEmp[k]) : selectedEmp[k] || '-'}</span>
                          <span className="font-semibold text-[#DC2626]">{typeof v === 'number' ? fmt(v) : v}</span>
                        </span>
                      </div>
                    ))}
                  </CardContent>
                </Card>
              )}
            </>
          )}

          <Button onClick={handleSubmit} disabled={submitting} className="w-full bg-[#DC2626] hover:bg-[#B91C1C] text-white" data-testid="rev-submit-btn">
            {submitting ? <Loader2 className="w-4 h-4 animate-spin mr-2" /> : <Send className="w-4 h-4 mr-2" />}
            Submit Proposal
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}


/* ====================================================================
   DETAIL DIALOG
   ==================================================================== */
function DetailDialog({ open, onOpenChange, revision, canApprove, onAction }) {
  const [comment, setComment] = useState('');
  const [acting, setActing] = useState(false);

  if (!revision) return null;
  const sc = STATUS_CONFIG[revision.status] || STATUS_CONFIG.pending;
  const StatusIcon = sc.icon;

  const handleAction = async (action) => {
    setActing(true);
    try {
      const res = await fetch(`${API_URL}/api/salary-revisions/${revision.revision_id}/action`, {
        method: 'POST', headers: h(), credentials: 'include',
        body: JSON.stringify({ action, comment }),
      });
      if (!res.ok) { const e = await res.json(); throw new Error(e.detail || 'Failed'); }
      toast.success(`Revision ${action}d`);
      onOpenChange(false);
      onAction();
    } catch (e) { toast.error(e.message); }
    finally { setActing(false); }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-lg">
            <Eye className="w-5 h-5 text-[#DC2626]" />
            Salary Revision Details
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-4 pt-2">
          {/* Header info */}
          <div className="flex items-center justify-between">
            <div>
              <p className="font-semibold text-slate-900">{revision.employee_name}</p>
              <p className="text-xs text-slate-500">{revision.department} &bull; {revision.employee_id}</p>
            </div>
            <Badge className={`${sc.color} gap-1`}>
              <StatusIcon className="w-3 h-3" /> {sc.label}
            </Badge>
          </div>

          <div className="grid grid-cols-2 gap-3 text-sm">
            <div><span className="text-slate-400 text-xs">Effective Date</span><br /><span className="font-medium">{revision.effective_date}</span></div>
            <div><span className="text-slate-400 text-xs">Proposed By</span><br /><span className="font-medium">{revision.proposed_by_email}</span></div>
          </div>

          <div>
            <span className="text-slate-400 text-xs">Reason</span>
            <p className="text-sm mt-0.5">{revision.reason}</p>
          </div>

          {/* Changes Table */}
          <Card className="border border-slate-200">
            <CardHeader className="p-3 border-b border-slate-100">
              <CardTitle className="text-sm font-semibold text-slate-700">Proposed Changes</CardTitle>
            </CardHeader>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow className="bg-slate-50">
                    <TableHead className="text-xs">Component</TableHead>
                    <TableHead className="text-xs text-right">Current</TableHead>
                    <TableHead className="text-xs text-right">Proposed</TableHead>
                    <TableHead className="text-xs text-right">Diff</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {Object.entries(revision.proposed_changes).map(([k, v]) => {
                    const cur = revision.current_salary?.[k];
                    const isNum = typeof v === 'number' && typeof cur === 'number';
                    const diff = isNum ? v - cur : null;
                    return (
                      <TableRow key={k} className="border-b border-slate-50" data-testid={`rev-detail-${k}`}>
                        <TableCell className="text-sm">{SALARY_LABELS[k] || k}</TableCell>
                        <TableCell className="text-sm text-right font-mono text-slate-500">{isNum ? fmt(cur) : (cur || '-')}</TableCell>
                        <TableCell className="text-sm text-right font-mono font-semibold">{isNum ? fmt(v) : v}</TableCell>
                        <TableCell className="text-sm text-right font-mono">
                          {diff !== null && (
                            <span className={diff > 0 ? 'text-green-600' : diff < 0 ? 'text-red-600' : 'text-slate-400'}>
                              {diff > 0 ? '+' : ''}{fmt(diff)}
                            </span>
                          )}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </CardContent>
          </Card>

          {/* Approval Log */}
          {revision.approval_log?.length > 0 && (
            <div>
              <p className="text-xs font-semibold text-slate-500 mb-1">Approval History</p>
              {revision.approval_log.map((log, i) => (
                <div key={i} className="flex items-center gap-2 text-sm py-1 border-b border-slate-50 last:border-0">
                  <Badge className={log.action === 'approve' ? 'bg-green-100 text-green-700' : 'bg-red-100 text-red-700'} variant="outline">
                    {log.action}
                  </Badge>
                  <span className="text-slate-600">{log.email}</span>
                  {log.comment && <span className="text-slate-400 text-xs">— {log.comment}</span>}
                </div>
              ))}
            </div>
          )}

          {/* Action Buttons (for Principal) */}
          {canApprove && revision.status === 'pending' && (
            <div className="space-y-3 border-t border-slate-100 pt-3">
              <Textarea placeholder="Comment (optional)" value={comment} onChange={e => setComment(e.target.value)}
                rows={2} className="rounded-sm" data-testid="rev-action-comment" />
              <div className="flex gap-3">
                <Button onClick={() => handleAction('approve')} disabled={acting}
                  className="flex-1 bg-green-600 hover:bg-green-700 text-white" data-testid="rev-approve-btn">
                  {acting ? <Loader2 className="w-4 h-4 animate-spin mr-2" /> : <CheckCircle className="w-4 h-4 mr-2" />}
                  Approve
                </Button>
                <Button onClick={() => handleAction('reject')} disabled={acting}
                  variant="outline" className="flex-1 border-red-300 text-red-600 hover:bg-red-50" data-testid="rev-reject-btn">
                  {acting ? <Loader2 className="w-4 h-4 animate-spin mr-2" /> : <XCircle className="w-4 h-4 mr-2" />}
                  Reject
                </Button>
              </div>
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}


/* ====================================================================
   MAIN PAGE
   ==================================================================== */
export default function SalaryRevision() {
  const { user } = useAuth();
  const { selectedEntity } = useOutletContext() || {};
  const entityId = selectedEntity?.entity_id;
  const role = user?.role;

  const canPropose = ['finance', 'hr', 'admin', 'super_admin'].includes(role);
  const canApprove = ['principal', 'admin', 'super_admin'].includes(role);

  const [revisions, setRevisions] = useState([]);
  const [employees, setEmployees] = useState([]);
  const [loading, setLoading] = useState(true);
  const [statusFilter, setStatusFilter] = useState('all');
  const [search, setSearch] = useState('');
  const [proposeOpen, setProposeOpen] = useState(false);
  const [selectedRev, setSelectedRev] = useState(null);

  const fetchRevisions = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (entityId) params.append('entity_id', entityId);
      if (statusFilter !== 'all') params.append('status', statusFilter);
      const res = await fetch(`${API_URL}/api/salary-revisions?${params}`, { headers: h(), credentials: 'include' });
      if (res.ok) setRevisions(await res.json());
    } catch (e) { toast.error('Failed to load revisions'); }
    finally { setLoading(false); }
  }, [entityId, statusFilter]);

  const fetchEmployees = useCallback(async () => {
    try {
      const params = new URLSearchParams({ is_active: 'true' });
      if (entityId) params.append('entity_id', entityId);
      const res = await fetch(`${API_URL}/api/employees?${params}`, { headers: h(), credentials: 'include' });
      if (res.ok) setEmployees(await res.json());
    } catch (e) { console.error(e); }
  }, [entityId]);

  useEffect(() => { fetchRevisions(); fetchEmployees(); }, [fetchRevisions, fetchEmployees]);

  const filtered = revisions.filter(r => {
    if (!search) return true;
    const q = search.toLowerCase();
    return (
      r.employee_name?.toLowerCase().includes(q) ||
      r.employee_id?.toLowerCase().includes(q) ||
      r.department?.toLowerCase().includes(q) ||
      r.proposed_by_email?.toLowerCase().includes(q)
    );
  });

  // KPI stats
  const pending = revisions.filter(r => r.status === 'pending').length;
  const approved = revisions.filter(r => r.status === 'approved').length;
  const rejected = revisions.filter(r => r.status === 'rejected').length;

  return (
    <div className="space-y-6 animate-fade-in" data-testid="salary-revision-page">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl md:text-3xl font-bold text-slate-900 dark:text-white tracking-tight">
            Salary Revisions
          </h1>
          <p className="text-slate-500 dark:text-slate-400 text-sm">
            Finance proposes, Principal approves
          </p>
        </div>
        {canPropose && (
          <Button onClick={() => setProposeOpen(true)} className="bg-[#DC2626] hover:bg-[#B91C1C] text-white gap-2" data-testid="propose-revision-btn">
            <Plus className="w-4 h-4" /> Propose Revision
          </Button>
        )}
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        {[
          { label: 'Total', value: revisions.length, icon: FileText, color: 'text-blue-600', bg: 'bg-blue-50' },
          { label: 'Pending', value: pending, icon: Clock, color: 'text-amber-600', bg: 'bg-amber-50' },
          { label: 'Approved', value: approved, icon: CheckCircle, color: 'text-green-600', bg: 'bg-green-50' },
          { label: 'Rejected', value: rejected, icon: XCircle, color: 'text-red-600', bg: 'bg-red-50' },
        ].map(s => (
          <Card key={s.label} className="border border-slate-200 rounded-sm shadow-sm">
            <CardContent className="p-4 flex items-center gap-3">
              <div className={`w-10 h-10 rounded-sm ${s.bg} flex items-center justify-center`}>
                <s.icon className={`w-5 h-5 ${s.color}`} />
              </div>
              <div>
                <p className="text-xs text-slate-500 tracking-wide">{s.label}</p>
                <p className="text-xl font-bold" style={{ fontFamily: 'JetBrains Mono, monospace' }}>{s.value}</p>
              </div>
            </CardContent>
          </Card>
        ))}
      </div>

      {/* Filters */}
      <div className="flex flex-col sm:flex-row gap-3">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
          <Input placeholder="Search by name, dept, employee ID..." className="pl-10 rounded-sm"
            value={search} onChange={e => setSearch(e.target.value)} data-testid="rev-search" />
        </div>
        <Select value={statusFilter} onValueChange={setStatusFilter}>
          <SelectTrigger className="w-40 rounded-sm" data-testid="rev-status-filter">
            <SelectValue placeholder="Status" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All Status</SelectItem>
            <SelectItem value="pending">Pending</SelectItem>
            <SelectItem value="approved">Approved</SelectItem>
            <SelectItem value="rejected">Rejected</SelectItem>
          </SelectContent>
        </Select>
      </div>

      {/* Table */}
      <Card className="border border-slate-200 rounded-sm shadow-sm">
        <CardContent className="p-0">
          {loading ? (
            <div className="p-6 space-y-3">
              {[...Array(5)].map((_, i) => <div key={i} className="h-12 bg-slate-100 rounded animate-pulse" />)}
            </div>
          ) : filtered.length === 0 ? (
            <div className="text-center py-16">
              <IndianRupee className="w-12 h-12 mx-auto text-slate-300 mb-3" />
              <p className="text-slate-500 font-medium">No salary revisions found</p>
              <p className="text-sm text-slate-400">{canPropose ? 'Click "Propose Revision" to create one' : 'No revisions pending your approval'}</p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow className="bg-slate-50">
                    <TableHead className="text-xs uppercase tracking-wider font-semibold text-slate-500">Employee</TableHead>
                    <TableHead className="text-xs uppercase tracking-wider font-semibold text-slate-500">Department</TableHead>
                    <TableHead className="text-xs uppercase tracking-wider font-semibold text-slate-500">Changes</TableHead>
                    <TableHead className="text-xs uppercase tracking-wider font-semibold text-slate-500">Effective</TableHead>
                    <TableHead className="text-xs uppercase tracking-wider font-semibold text-slate-500">Proposed By</TableHead>
                    <TableHead className="text-xs uppercase tracking-wider font-semibold text-slate-500">Status</TableHead>
                    <TableHead className="text-xs uppercase tracking-wider font-semibold text-slate-500 w-20"></TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filtered.map(rev => {
                    const sc = STATUS_CONFIG[rev.status] || STATUS_CONFIG.pending;
                    const StatusIcon = sc.icon;
                    const changeCount = Object.keys(rev.proposed_changes || {}).length;
                    return (
                      <TableRow key={rev.revision_id} className="border-b border-slate-100 hover:bg-slate-50 transition-colors" data-testid={`rev-row-${rev.revision_id}`}>
                        <TableCell>
                          <p className="text-sm font-medium">{rev.employee_name}</p>
                          <p className="text-xs text-slate-400 font-mono">{rev.employee_id}</p>
                        </TableCell>
                        <TableCell className="text-sm text-slate-600">{rev.department}</TableCell>
                        <TableCell>
                          <Badge variant="outline" className="text-xs">{changeCount} component{changeCount !== 1 ? 's' : ''}</Badge>
                        </TableCell>
                        <TableCell className="text-sm font-mono text-slate-600">
                          <div className="flex items-center gap-1">
                            <CalendarDays className="w-3 h-3 text-slate-400" />
                            {rev.effective_date}
                          </div>
                        </TableCell>
                        <TableCell className="text-sm text-slate-600">{rev.proposed_by_email?.split('@')[0]}</TableCell>
                        <TableCell>
                          <Badge className={`${sc.color} gap-1 text-xs`}>
                            <StatusIcon className="w-3 h-3" /> {sc.label}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          <Button variant="ghost" size="sm" onClick={() => setSelectedRev(rev)} data-testid={`rev-view-${rev.revision_id}`}>
                            <Eye className="w-4 h-4 text-slate-500" />
                          </Button>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Dialogs */}
      <ProposeDialog open={proposeOpen} onOpenChange={setProposeOpen}
        employees={employees} entityId={entityId} onCreated={fetchRevisions} />
      <DetailDialog open={!!selectedRev} onOpenChange={v => { if (!v) setSelectedRev(null); }}
        revision={selectedRev} canApprove={canApprove} onAction={fetchRevisions} />
    </div>
  );
}

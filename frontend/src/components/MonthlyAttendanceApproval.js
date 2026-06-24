/**
 * Monthly Attendance Approval — HR locks the month's attendance before payroll.
 *
 * Flow:
 *   1. HR picks a month and reviews the live preview of every employee's
 *      working_days / present_days / approved_leave_days / payable_days.
 *   2. HR clicks "Lock & Approve" -> POSTs to /monthly-approval/{entity_id}/{month}/approve.
 *   3. Once locked, payroll can be generated. HR can "Unlock" while no payroll exists.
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
  Lock, Unlock, ShieldCheck, Loader2, AlertTriangle, Calendar, ChevronRight, FileText, Users
} from 'lucide-react';
import { toast } from 'sonner';
import { API_BASE as API_URL } from '../lib/apiBase';
import { safeJson } from '../lib/safeJson';

const headers = () => {
  const t = localStorage.getItem('hrms-token');
  return t ? { 'Authorization': `Bearer ${t}`, 'Content-Type': 'application/json' } : { 'Content-Type': 'application/json' };
};

const currentMonth = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
};

export function MonthlyAttendanceApproval({ entityId }) {
  const [month, setMonth] = useState(currentMonth());
  const [workingDaysOverride, setWorkingDaysOverride] = useState('');
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState(null);
  const [acting, setActing] = useState(false);

  const refresh = useCallback(async () => {
    if (!entityId) {
      toast.error('Pick an Institute / Branch in the top selector first.');
      return;
    }
    setLoading(true);
    try {
      const res = await fetch(
        `${API_URL}/api/attendance/monthly-approval/${entityId}/${month}`,
        { headers: headers(), credentials: 'include' }
      );
      const d = await safeJson(res);
      if (!res.ok) throw new Error(d.detail || 'Failed to load monthly approval status');
      setData(d);
      if (!workingDaysOverride && d.default_working_days) {
        setWorkingDaysOverride(String(d.locked?.working_days || d.default_working_days));
      }
    } catch (e) {
      toast.error(e.message);
    } finally {
      setLoading(false);
    }
  }, [entityId, month, workingDaysOverride]);

  useEffect(() => {
    if (entityId) refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [entityId, month]);

  const approve = async () => {
    if (!entityId) return;
    if (!window.confirm(
      `Lock attendance for ${month}?\n\nOnce locked, payroll can be generated. ` +
      `You can still unlock the month as long as no payroll record exists for it.`
    )) return;
    setActing(true);
    try {
      const url = new URL(`${API_URL}/api/attendance/monthly-approval/${entityId}/${month}/approve`);
      if (workingDaysOverride) url.searchParams.set('working_days', workingDaysOverride);
      const res = await fetch(url, { method: 'POST', headers: headers(), credentials: 'include' });
      const d = await safeJson(res);
      if (!res.ok) throw new Error(d.detail || 'Failed to approve');
      toast.success(d.message || 'Attendance locked for the month');
      refresh();
    } catch (e) {
      toast.error(e.message);
    } finally {
      setActing(false);
    }
  };

  const unlock = async () => {
    if (!entityId) return;
    if (!window.confirm(`Unlock attendance for ${month}? You will need to re-approve before generating payroll.`)) return;
    setActing(true);
    try {
      const res = await fetch(
        `${API_URL}/api/attendance/monthly-approval/${entityId}/${month}/unlock`,
        { method: 'POST', headers: headers(), credentials: 'include' }
      );
      const d = await safeJson(res);
      if (!res.ok) throw new Error(d.detail || 'Failed to unlock');
      toast.success(d.message);
      refresh();
    } catch (e) {
      toast.error(e.message);
    } finally {
      setActing(false);
    }
  };

  const locked = data?.locked && data.locked.locked;
  const previewRows = locked ? (data?.locked?.employees_snapshot || []) : (data?.preview || []);

  return (
    <div className="space-y-4" data-testid="monthly-attendance-approval">
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-base flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-[#DC2626]" />
            Monthly Attendance Approval — Payroll Gateway
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            <div className="space-y-1">
              <Label className="text-xs">Month</Label>
              <Input
                type="month"
                value={month}
                onChange={(e) => setMonth(e.target.value)}
                data-testid="ma-month-picker"
              />
            </div>
            <div className="space-y-1">
              <Label className="text-xs">Working Days (override)</Label>
              <Input
                type="number"
                min="1"
                max="31"
                value={workingDaysOverride}
                onChange={(e) => setWorkingDaysOverride(e.target.value)}
                placeholder={data?.default_working_days ? `default ${data.default_working_days}` : 'auto'}
                data-testid="ma-working-days"
                disabled={locked}
              />
              <p className="text-[10px] text-slate-500">
                Default = Mon-Sat for {month}. Override if your institute observes other holidays.
              </p>
            </div>
            <div className="space-y-1 lg:col-span-2 flex items-end gap-2">
              <Button
                variant="outline"
                onClick={refresh}
                disabled={loading || acting}
                data-testid="ma-refresh-btn"
              >
                {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : 'Refresh Preview'}
              </Button>
              {!locked ? (
                <Button
                  onClick={approve}
                  disabled={loading || acting || !previewRows.length}
                  className="bg-[#DC2626] hover:bg-[#B91C1C] text-white"
                  data-testid="ma-approve-btn"
                >
                  {acting ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : <Lock className="w-4 h-4 mr-1" />}
                  Lock & Approve
                </Button>
              ) : (
                <Button
                  onClick={unlock}
                  disabled={loading || acting || (data?.payroll_already_generated || 0) > 0}
                  variant="outline"
                  className="border-amber-300 text-amber-700 hover:bg-amber-50"
                  data-testid="ma-unlock-btn"
                >
                  {acting ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : <Unlock className="w-4 h-4 mr-1" />}
                  Unlock
                </Button>
              )}
            </div>
          </div>

          {/* Status banner */}
          {data && (
            <div
              className={`flex items-start gap-3 p-3 rounded-lg border ${
                locked
                  ? 'bg-green-50 border-green-200'
                  : 'bg-amber-50 border-amber-200'
              }`}
              data-testid="ma-status-banner"
            >
              {locked ? (
                <ShieldCheck className="w-5 h-5 text-green-600 mt-0.5" />
              ) : (
                <AlertTriangle className="w-5 h-5 text-amber-600 mt-0.5" />
              )}
              <div className="text-sm">
                {locked ? (
                  <>
                    <p className="font-semibold text-green-800">Attendance Locked for {month}</p>
                    <p className="text-xs text-green-700 mt-0.5">
                      {data.locked.employees_snapshot?.length || 0} employees · Working Days: {data.locked.working_days} · Approved by {data.locked.approved_by} on {data.locked.approved_at?.slice(0, 10)}
                    </p>
                    <p className="text-xs text-green-600 mt-1 flex items-center gap-1">
                      <ChevronRight className="w-3 h-3" /> Payroll can now be generated for this month.
                    </p>
                    {(data.payroll_already_generated || 0) > 0 && (
                      <p className="text-xs text-blue-700 mt-1">
                        {data.payroll_already_generated} payroll record(s) already generated · Unlock disabled.
                      </p>
                    )}
                  </>
                ) : (
                  <>
                    <p className="font-semibold text-amber-800">Pending HR Approval for {month}</p>
                    <p className="text-xs text-amber-700 mt-0.5">
                      Review the preview below. Click <strong>Lock &amp; Approve</strong> when ready — payroll generation is BLOCKED until this is done.
                    </p>
                  </>
                )}
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-sm flex items-center justify-between">
            <span className="flex items-center gap-2">
              <Users className="w-4 h-4" />
              {locked ? 'Locked Snapshot' : 'Live Preview'} ({previewRows.length} employees)
            </span>
            <span className="text-xs font-normal text-slate-500">
              {locked && data?.locked?.approved_at ? `Approved ${data.locked.approved_at.slice(0, 10)}` : ''}
            </span>
          </CardTitle>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          {loading ? (
            <div className="text-center py-8 text-slate-500 text-sm" data-testid="ma-loading">
              <Loader2 className="w-5 h-5 animate-spin mx-auto mb-2" /> Loading…
            </div>
          ) : !previewRows.length ? (
            <div className="text-center py-8 text-slate-500 text-sm" data-testid="ma-empty">
              No employees found for this entity. Pick an Institute/Branch in the top selector.
            </div>
          ) : (
            <Table className="min-w-[800px]" data-testid="ma-snapshot-table">
              <TableHeader>
                <TableRow>
                  <TableHead>Employee</TableHead>
                  <TableHead>Designation</TableHead>
                  <TableHead className="text-center">Type</TableHead>
                  <TableHead className="text-center">Working</TableHead>
                  <TableHead className="text-center">Present</TableHead>
                  <TableHead className="text-center">Approved Leaves</TableHead>
                  <TableHead className="text-center">Late Marks</TableHead>
                  <TableHead className="text-center">Payable Days</TableHead>
                  <TableHead className="text-center">Unapproved Absent</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {previewRows.map(r => (
                  <TableRow key={r.employee_id} data-testid={`ma-row-${r.employee_id}`}>
                    <TableCell>
                      <div className="text-sm font-medium">{r.employee_name || r.employee_id}</div>
                      <div className="text-xs text-slate-500">{r.department || '—'}</div>
                    </TableCell>
                    <TableCell className="text-xs">{r.designation || '—'}</TableCell>
                    <TableCell className="text-center">
                      <Badge
                        variant="outline"
                        className={`text-[10px] ${r.salary_type === 'consolidated' ? 'border-amber-300 text-amber-700' : 'border-blue-300 text-blue-700'}`}
                      >
                        {r.salary_type === 'consolidated' ? 'Consolidated' : 'Breakdown'}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-center text-sm">{r.working_days}</TableCell>
                    <TableCell className="text-center text-sm font-semibold text-green-700">{r.present_days}</TableCell>
                    <TableCell className="text-center text-sm">{r.approved_leave_days}</TableCell>
                    <TableCell className="text-center text-sm">
                      {r.late_marks > 0 ? (
                        <Badge className="bg-red-100 text-red-700 text-[10px]">{r.late_marks}</Badge>
                      ) : (
                        <span className="text-slate-400">0</span>
                      )}
                    </TableCell>
                    <TableCell className="text-center text-sm font-bold">{r.payable_days}</TableCell>
                    <TableCell className="text-center text-sm">
                      {r.unapproved_absent_days > 0 ? (
                        <Badge className="bg-red-100 text-red-700 text-[10px]">{r.unapproved_absent_days}</Badge>
                      ) : (
                        <span className="text-slate-400">0</span>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      {locked && (
        <Card className="bg-blue-50 border-blue-200">
          <CardContent className="p-4 flex items-start gap-3">
            <FileText className="w-5 h-5 text-blue-600 mt-0.5" />
            <div className="text-sm">
              <p className="font-semibold text-blue-900">Next step → Generate Payroll</p>
              <p className="text-xs text-blue-700 mt-1">
                Head over to <strong>Payroll</strong> and click <em>Generate Bulk Payroll</em> to create salary records
                using this locked snapshot. HR can still edit individual values (Bus Charges, Advance, Local Mart, etc.)
                before final approval.
              </p>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

export default MonthlyAttendanceApproval;

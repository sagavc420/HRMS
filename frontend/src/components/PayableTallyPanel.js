/**
 * Payable-day tally panel — opens when HR clicks a Payable Days number.
 *
 * Always shows the full month tally (every bucket + both equations). The red
 * "does not match — reason & how to fix" block and the one-click fix actions only
 * appear when the days do NOT add up to the month.
 */
import React, { useState, useEffect } from 'react';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { CheckCircle2, AlertTriangle, Wrench, CalendarDays, Loader2, RotateCcw } from 'lucide-react';
import { toast } from 'sonner';
import { API_BASE as API_URL } from '../lib/apiBase';
import { safeJson } from '../lib/safeJson';

const headers = () => {
  const t = localStorage.getItem('hrms-token');
  return t ? { Authorization: `Bearer ${t}`, 'Content-Type': 'application/json' } : { 'Content-Type': 'application/json' };
};

const CODE_STYLE = {
  P: 'bg-emerald-100 text-emerald-800 border-emerald-200',
  HP: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  L: 'bg-blue-100 text-blue-800 border-blue-200',
  HL: 'bg-blue-50 text-blue-700 border-blue-200',
  LWP: 'bg-red-100 text-red-800 border-red-200',
  HLWP: 'bg-red-50 text-red-700 border-red-200',
  WO: 'bg-slate-100 text-slate-600 border-slate-200',
  HO: 'bg-amber-100 text-amber-800 border-amber-200',
  A: 'bg-rose-200 text-rose-900 border-rose-300',
  HA: 'bg-rose-100 text-rose-800 border-rose-200',
};

const Cell = ({ label, value, tone = 'text-slate-800' }) => (
  <div className="flex items-baseline gap-1">
    <span className="text-slate-500">{label}:</span>
    <strong className={tone}>{value}</strong>
  </div>
);

export function PayableTallyPanel({ row, entityId, month, locked, onChanged }) {
  const [busy, setBusy] = useState(false);
  const [showDays, setShowDays] = useState(false);
  const [picked, setPicked] = useState(() => new Set(row.unexplained_dates || []));

  // Keep the chip selection in sync when the snapshot refreshes or another row opens
  useEffect(() => {
    setPicked(new Set(row.unexplained_dates || []));
  }, [row.employee_id, row.unexplained_dates]);

  const legacy = row.accounted_days === undefined || row.accounted_days === null;
  const codes = (row.day_codes || '').split('|').filter(Boolean);
  const dates = row.unexplained_dates || [];
  const selected = dates.filter((d) => picked.has(d));

  const togglePick = (d) => {
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(d)) next.delete(d); else next.add(d);
      return next;
    });
  };

  const run = async (kind) => {
    if (!selected.length) {
      toast.error('Select at least one date first.');
      return;
    }
    setBusy(true);
    try {
      if (kind === 'lwp') {
        const res = await fetch(
          `${API_URL}/api/attendance/monthly-approval/${entityId}/${month}/mark-lwp`,
          { method: 'POST', headers: headers(), credentials: 'include',
            body: JSON.stringify({ employee_id: row.employee_id, dates: selected }) });
        const d = await safeJson(res);
        if (!res.ok) throw new Error(d.detail || 'Failed to mark Leave Without Pay');
        toast.success(d.message);
      } else {
        const type = kind === 'weekoff' ? 'weekly_off' : 'institute';
        const label = kind === 'weekoff' ? 'Weekly Off' : 'Holiday';
        for (const d of selected) {
          const res = await fetch(
            `${API_URL}/api/attendance/holidays?entity_id=${entityId}&holiday_date=${d}`
            + `&label=${encodeURIComponent(label)}&holiday_type=${type}`,
            { method: 'POST', headers: headers(), credentials: 'include' });
          if (!res.ok) {
            const e = await safeJson(res);
            throw new Error(e.detail || `Failed to mark ${d}`);
          }
        }
        toast.success(`${selected.length} date(s) marked as ${label} for the whole institute`);
      }
      onChanged?.();
    } catch (e) {
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3 py-1" data-testid={`tally-panel-${row.employee_id}`}>
      <p className="font-semibold text-slate-800">
        {row.employee_name} — how {row.payable_days} net payable day(s) were calculated
      </p>

      {legacy ? (
        <div className="rounded border border-amber-300 bg-amber-50 p-2 text-amber-900" data-testid="tally-legacy-note">
          This locked snapshot was created before the new day tally. Click <strong>Recalculate</strong> (or
          Unlock → Lock &amp; Approve) to rebuild it with the full day-by-day breakdown.
        </div>
      ) : (
        <>
          <div className="rounded-md border border-slate-200 bg-white p-2.5 space-y-1 font-mono text-[11px]">
            <p data-testid={`tally-eq-${row.employee_id}`}>{row.tally_equation}</p>
            <p className="text-[#DC2626] font-semibold" data-testid={`payable-eq-${row.employee_id}`}>
              {row.payable_equation}
            </p>
          </div>

          <div className="grid grid-cols-2 md:grid-cols-4 gap-x-6 gap-y-1">
            <Cell label="Days in month" value={row.month_days} />
            <Cell label="Present (worked)" value={row.present_days} tone="text-emerald-700" />
            <Cell label="Approved paid leave" value={row.approved_leave_days} tone="text-blue-700" />
            <Cell label="Leave without pay" value={row.lwp_days ?? 0} tone="text-red-700" />
            <Cell label="Weekly offs" value={row.week_off_days ?? 0} />
            <Cell label="Holidays (HR marked)" value={row.paid_holidays ?? 0} tone="text-amber-700" />
            <Cell label="Absent (unexplained)" value={row.absent_days ?? 0} tone="text-rose-700" />
            <Cell label="Late marks" value={`${row.late_marks} (−${row.late_deduction || 0} day)`} />
          </div>

          {row.leave_by_type && Object.keys(row.leave_by_type).length > 0 && (
            <div className="flex flex-wrap items-center gap-1" data-testid={`leave-split-${row.employee_id}`}>
              <span className="text-slate-500">Leave split by category:</span>
              {Object.entries(row.leave_by_type).map(([t, d]) => (
                <Badge key={t} variant="outline" className="text-[10px]">{t}: {d}</Badge>
              ))}
            </div>
          )}

          {row.worked_on_off_days > 0 && (
            <p className="text-[11px] text-slate-500">
              {row.worked_on_off_days} day(s) were worked on a weekly off / holiday — already paid as an off
              day. Raise a Comp-Off request to compensate the extra work.
            </p>
          )}

          {row.tally_ok ? (
            <div className="rounded border border-emerald-300 bg-emerald-50 p-2 text-emerald-900 flex items-start gap-2"
              data-testid={`tally-ok-${row.employee_id}`}>
              <CheckCircle2 className="w-4 h-4 mt-0.5" />
              <span>
                <strong>Tally OK.</strong> All {row.month_days} days of {month} are accounted for and the net
                payable days match. Nothing to fix.
              </span>
            </div>
          ) : (
            <div className="rounded border border-red-300 bg-red-50 p-2.5 text-red-900 space-y-2"
              data-testid={`tally-mismatch-${row.employee_id}`}>
              <p className="font-semibold flex items-center gap-1.5">
                <AlertTriangle className="w-4 h-4" /> Days do not match — why
              </p>
              <ul className="list-disc ml-5 space-y-0.5">
                {(row.mismatch_reasons || []).map((r, i) => <li key={i}>{r}</li>)}
              </ul>
              {(row.fix_steps || []).length > 0 && (
                <>
                  <p className="font-semibold flex items-center gap-1.5 pt-1">
                    <Wrench className="w-4 h-4" /> Steps to make it match
                  </p>
                  <ol className="list-decimal ml-5 space-y-0.5">
                    {row.fix_steps.map((s, i) => <li key={i}>{s}</li>)}
                  </ol>
                </>
              )}

              {dates.length > 0 && !locked && (
                <div className="bg-white/70 rounded border border-red-200 p-2 space-y-2">
                  <p className="text-[11px] text-slate-600">
                    Unaccounted dates — tap to select, then apply a fix
                    ({selected.length} of {dates.length} selected):
                  </p>
                  <div className="flex flex-wrap gap-1 max-h-28 overflow-y-auto">
                    {dates.map((d) => (
                      <button key={d} type="button" onClick={() => togglePick(d)}
                        data-testid={`fix-date-${d}`} aria-pressed={picked.has(d)}
                        className={`px-2 py-0.5 rounded border text-[10px] font-mono transition-colors ${
                          picked.has(d)
                            ? 'bg-[#DC2626] border-[#DC2626] text-white'
                            : 'bg-white border-slate-300 text-slate-600 hover:border-[#DC2626]'
                        }`}>
                        {d.slice(8)}/{d.slice(5, 7)}
                      </button>
                    ))}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button size="sm" variant="outline" disabled={busy} onClick={() => run('holiday')}
                      className="h-7 text-[11px] border-amber-400 text-amber-800 hover:bg-amber-50"
                      data-testid={`fix-mark-holiday-${row.employee_id}`}>
                      {busy ? <Loader2 className="w-3 h-3 mr-1 animate-spin" /> : null} Mark Holiday
                    </Button>
                    <Button size="sm" variant="outline" disabled={busy} onClick={() => run('weekoff')}
                      className="h-7 text-[11px] border-blue-400 text-blue-800 hover:bg-blue-50"
                      data-testid={`fix-mark-weekoff-${row.employee_id}`}>
                      Mark Weekly Off
                    </Button>
                    <Button size="sm" variant="outline" disabled={busy} onClick={() => run('lwp')}
                      className="h-7 text-[11px] border-red-400 text-red-800 hover:bg-red-50"
                      data-testid={`fix-mark-lwp-${row.employee_id}`}>
                      Mark LWP (unpaid)
                    </Button>
                    <span className="text-[10px] text-slate-500 self-center">
                      Holiday / Weekly Off apply to the whole institute · LWP applies to this staff member only
                    </span>
                  </div>
                </div>
              )}
              {locked && (
                <p className="text-[11px] flex items-center gap-1">
                  <RotateCcw className="w-3 h-3" /> Unlock the month to apply any fix.
                </p>
              )}
            </div>
          )}

          <div>
            <Button size="sm" variant="ghost" className="h-7 text-[11px]"
              onClick={() => setShowDays((s) => !s)} data-testid={`day-grid-toggle-${row.employee_id}`}>
              <CalendarDays className="w-3 h-3 mr-1" />
              {showDays ? 'Hide' : 'View'} day-by-day
            </Button>
            {showDays && (
              <div className="mt-2 space-y-2" data-testid={`day-grid-${row.employee_id}`}>
                <div className="flex flex-wrap gap-1">
                  {codes.map((c, i) => (
                    <div key={i}
                      className={`w-10 rounded border text-center py-0.5 text-[9px] font-semibold ${CODE_STYLE[c.split('+')[0]] || 'bg-white border-slate-200'}`}
                      title={`${month}-${String(i + 1).padStart(2, '0')} → ${c}`}>
                      <div className="text-[9px] opacity-70">{i + 1}</div>
                      <div>{c}</div>
                    </div>
                  ))}
                </div>
                <p className="text-[10px] text-slate-500">
                  P Present · HP Half Present · L Paid Leave · HL Half Leave · LWP Leave Without Pay ·
                  WO Weekly Off · HO Holiday · A Absent
                </p>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}

export default PayableTallyPanel;

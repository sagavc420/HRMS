import React, { useState, useEffect, useCallback } from 'react';
import { Card, CardContent } from './ui/card';
import { Input } from './ui/input';
import { Badge } from './ui/badge';
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow
} from './ui/table';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue
} from './ui/select';
import { Search, Clock3 } from 'lucide-react';
import { toast } from 'sonner';
import { API_BASE as API_URL } from '../lib/apiBase';

const getHeaders = () => {
  const token = localStorage.getItem('hrms-token');
  return token ? { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' } : {};
};

const STATUS_BADGE = {
  active: <Badge className="bg-emerald-100 text-emerald-700 border-emerald-200">Active</Badge>,
  expiring_soon: <Badge className="bg-red-100 text-red-700 border-red-200">Expiring Soon</Badge>,
  expired: <Badge className="bg-slate-200 text-slate-500 border-slate-300 line-through">Expired</Badge>,
};

export const CompOffRegister = ({ selectedEntity }) => {
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');

  const fetchRows = useCallback(async () => {
    setLoading(true);
    try {
      const params = selectedEntity ? `?entity_id=${selectedEntity.entity_id}` : '';
      const res = await fetch(`${API_URL}/api/comp-off/register${params}`, { headers: getHeaders(), credentials: 'include' });
      if (res.ok) setRows(await res.json());
    } catch { toast.error('Failed to load comp-off register'); }
    finally { setLoading(false); }
  }, [selectedEntity]);

  useEffect(() => { fetchRows(); }, [fetchRows]);

  const filtered = rows.filter(r => {
    if (statusFilter !== 'all' && r.status !== statusFilter) return false;
    const s = search.toLowerCase();
    return !s || (r.employee_name || '').toLowerCase().includes(s) || (r.employee_id || '').toLowerCase().includes(s);
  });

  const counts = rows.reduce((m, r) => { m[r.status] = (m[r.status] || 0) + 1; return m; }, {});

  return (
    <div className="space-y-4" data-testid="comp-off-register">
      <div className="flex flex-col md:flex-row gap-3 md:items-center">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
          <Input placeholder="Search employee..." className="pl-10" value={search}
            onChange={e => setSearch(e.target.value)} data-testid="co-register-search" />
        </div>
        <Select value={statusFilter} onValueChange={setStatusFilter}>
          <SelectTrigger className="w-full md:w-44" data-testid="co-register-status-filter"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All statuses</SelectItem>
            <SelectItem value="active">Active</SelectItem>
            <SelectItem value="expiring_soon">Expiring Soon</SelectItem>
            <SelectItem value="expired">Expired</SelectItem>
          </SelectContent>
        </Select>
        <div className="flex gap-2 text-xs">
          <Badge variant="outline" className="border-emerald-300 text-emerald-700">{counts.active || 0} active</Badge>
          <Badge variant="outline" className="border-red-300 text-red-700">{counts.expiring_soon || 0} expiring</Badge>
          <Badge variant="outline" className="border-slate-300 text-slate-500">{counts.expired || 0} expired</Badge>
        </div>
      </div>

      {loading ? (
        <div className="space-y-3">{[...Array(4)].map((_, i) => <div key={i} className="h-12 bg-slate-100 rounded animate-pulse" />)}</div>
      ) : (
        <Card>
          <CardContent className="p-0">
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Employee</TableHead>
                    <TableHead>Department</TableHead>
                    <TableHead className="text-center">Worked On</TableHead>
                    <TableHead className="text-center">Days</TableHead>
                    <TableHead className="text-center">Credited On</TableHead>
                    <TableHead className="text-center">Expires On</TableHead>
                    <TableHead className="text-center">Days Left</TableHead>
                    <TableHead className="text-center">Current Balance</TableHead>
                    <TableHead>Status</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filtered.map(r => (
                    <TableRow key={r.credit_id} data-testid={`co-register-row-${r.credit_id}`}
                      className={r.status === 'expired' ? 'opacity-60' : r.status === 'expiring_soon' ? 'bg-red-50' : ''}>
                      <TableCell>
                        <p className="text-sm font-medium">{r.employee_name}</p>
                        <code className="text-[10px] text-slate-400">{r.employee_id}</code>
                      </TableCell>
                      <TableCell className="text-xs">{r.department || '—'}</TableCell>
                      <TableCell className="text-center text-xs font-medium">{r.worked_on || '—'}</TableCell>
                      <TableCell className="text-center text-xs">{r.days}</TableCell>
                      <TableCell className="text-center text-xs text-slate-500">{r.credited_on}</TableCell>
                      <TableCell className="text-center text-xs font-semibold">{r.expires_at}</TableCell>
                      <TableCell className={`text-center text-xs font-semibold ${r.days_left != null && r.days_left <= 3 && r.status !== 'expired' ? 'text-red-600' : ''}`}>
                        {r.status === 'expired' ? '—' : (r.days_left != null ? r.days_left : '—')}
                      </TableCell>
                      <TableCell className="text-center text-xs">{r.current_balance}</TableCell>
                      <TableCell>{STATUS_BADGE[r.status]}</TableCell>
                    </TableRow>
                  ))}
                  {filtered.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={9} className="text-center py-10 text-slate-500 text-sm">
                        <Clock3 className="w-6 h-6 mx-auto mb-2 text-slate-300" />
                        No comp-off credits found
                      </TableCell>
                    </TableRow>
                  )}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
};

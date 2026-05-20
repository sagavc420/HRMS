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
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription
} from '../components/ui/dialog';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue
} from '../components/ui/select';
import {
  Tabs, TabsContent, TabsList, TabsTrigger
} from '../components/ui/tabs';
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow
} from '../components/ui/table';
import {
  Briefcase, Plus, QrCode, Link2, Copy, Download, Trash2,
  Loader2, FileText, Search, CheckCircle, XCircle, Eye, ExternalLink
} from 'lucide-react';
import { toast } from 'sonner';

import { API_BASE as API } from '../lib/apiBase';

const headers = () => {
  const t = localStorage.getItem('hrms-token');
  return t ? { Authorization: `Bearer ${t}` } : {};
};
const jheaders = () => ({ 'Content-Type': 'application/json', ...headers() });

const CATEGORIES = ['Teaching', 'Non-Teaching', 'Technical', 'Admin'];
const STATUS_BADGES = {
  submitted: { label: 'Submitted', cls: 'bg-blue-100 text-blue-700' },
  shortlisted: { label: 'Shortlisted', cls: 'bg-amber-100 text-amber-700' },
  hod_review: { label: 'HOD Review', cls: 'bg-violet-100 text-violet-700' },
  forwarded_to_director: { label: 'Director Review', cls: 'bg-fuchsia-100 text-fuchsia-700' },
  recommended: { label: 'Recommended', cls: 'bg-teal-100 text-teal-700' },
  approved: { label: 'Approved', cls: 'bg-emerald-100 text-emerald-700' },
  hired: { label: 'Hired', cls: 'bg-green-200 text-green-800' },
  rejected: { label: 'Rejected', cls: 'bg-red-100 text-red-700' },
};

export default function Recruitment() {
  const { user } = useAuth();
  const ctx = useOutletContext() || {};
  const selectedEntity = ctx.selectedEntity;

  const [tab, setTab] = useState('jobs');
  const [jobs, setJobs] = useState([]);
  const [applications, setApplications] = useState([]);
  const [loading, setLoading] = useState(true);
  const [employees, setEmployees] = useState([]);

  const [jobDialogOpen, setJobDialogOpen] = useState(false);
  const [creatingJob, setCreatingJob] = useState(false);
  const blankForm = {
    title: '', category: 'Teaching', department: '', designation: '',
    vacancies: 1, min_experience_years: 0, pay_scale: '', eligibility: '',
    description: '', deadline: '', assigned_hod_employee_id: ''
  };
  const [jobForm, setJobForm] = useState(blankForm);
  const [qrJob, setQrJob] = useState(null);
  const [appDetail, setAppDetail] = useState(null);
  const [filters, setFilters] = useState({ job_code: '', department: '', category: '', status: '' });
  const [searchTerm, setSearchTerm] = useState('');

  const isHRorAdmin = ['hr', 'admin', 'super_admin'].includes(user?.role);

  const fetchJobs = useCallback(async () => {
    try {
      const res = await fetch(`${API}/api/recruitment/jobs`, { headers: headers(), credentials: 'include' });
      if (res.ok) setJobs(await res.json());
    } catch (e) { console.error(e); }
  }, []);

  const fetchApplications = useCallback(async () => {
    try {
      const q = new URLSearchParams();
      if (filters.job_code) q.set('job_code', filters.job_code);
      if (filters.department) q.set('department', filters.department);
      if (filters.category) q.set('category', filters.category);
      if (filters.status) q.set('status', filters.status);
      const res = await fetch(`${API}/api/recruitment/applications?${q}`, { headers: headers(), credentials: 'include' });
      if (res.ok) setApplications(await res.json());
    } catch (e) { console.error(e); }
  }, [filters]);

  const fetchEmployees = useCallback(async () => {
    try {
      const res = await fetch(`${API}/api/employees`, { headers: headers(), credentials: 'include' });
      if (res.ok) {
        const data = await res.json();
        setEmployees(Array.isArray(data) ? data : (data.employees || []));
      }
    } catch (e) { console.error(e); }
  }, []);

  useEffect(() => {
    const run = async () => {
      setLoading(true);
      await Promise.all([fetchJobs(), fetchApplications(), fetchEmployees()]);
      setLoading(false);
    };
    run();
  }, [fetchJobs, fetchApplications, fetchEmployees]);

  useEffect(() => { fetchApplications(); }, [filters, fetchApplications]);

  const handleCreateJob = async (e) => {
    e.preventDefault();
    if (!jobForm.title || !jobForm.category) { toast.error('Title and category are required'); return; }
    setCreatingJob(true);
    try {
      const payload = {
        ...jobForm,
        vacancies: Number(jobForm.vacancies) || 1,
        min_experience_years: Number(jobForm.min_experience_years) || 0,
        entity_id: selectedEntity?.entity_id || '',
        public_base_url: window.location.origin
      };
      const res = await fetch(`${API}/api/recruitment/jobs`, {
        method: 'POST', headers: jheaders(), credentials: 'include',
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Failed');
      toast.success('Job posting created');
      setJobDialogOpen(false); setJobForm(blankForm); setQrJob(data);
      await fetchJobs();
    } catch (err) { toast.error(err.message); }
    finally { setCreatingJob(false); }
  };

  const handleDeleteJob = async (job_id) => {
    if (!window.confirm('Delete this job posting? This is permanent.')) return;
    try {
      const res = await fetch(`${API}/api/recruitment/jobs/${job_id}`, { method: 'DELETE', headers: headers(), credentials: 'include' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Delete failed');
      toast.success('Job deleted'); fetchJobs();
    } catch (err) { toast.error(err.message); }
  };

  const handleToggleJobStatus = async (job) => {
    const newStatus = job.status === 'active' ? 'closed' : 'active';
    try {
      const res = await fetch(`${API}/api/recruitment/jobs/${job.job_id}`, {
        method: 'PUT', headers: jheaders(), credentials: 'include',
        body: JSON.stringify({ status: newStatus })
      });
      if (!res.ok) throw new Error((await res.json()).detail || 'Update failed');
      toast.success(`Job marked ${newStatus}`); fetchJobs();
    } catch (err) { toast.error(err.message); }
  };

  const copyToClipboard = (text) => {
    navigator.clipboard.writeText(text).then(() => toast.success('Copied!'), () => toast.error('Copy failed'));
  };

  const downloadQR = async (job_code, title) => {
    try {
      const res = await fetch(`${API}/api/recruitment/public/jobs/${job_code}/qr`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = `QR_${title.replace(/[^a-z0-9]+/gi, '_')}_${job_code}.png`; a.click();
      URL.revokeObjectURL(url);
    } catch { toast.error('QR download failed'); }
  };

  const downloadExcel = async () => {
    try {
      const q = new URLSearchParams();
      if (filters.job_code) q.set('job_code', filters.job_code);
      if (filters.department) q.set('department', filters.department);
      if (filters.category) q.set('category', filters.category);
      const res = await fetch(`${API}/api/recruitment/applications-export?${q}`, { headers: headers(), credentials: 'include' });
      if (!res.ok) throw new Error('Export failed');
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = `recruitment_applications_${new Date().toISOString().slice(0, 10)}.xlsx`; a.click();
      URL.revokeObjectURL(url);
      toast.success('Excel downloaded');
    } catch (err) { toast.error(err.message); }
  };

  const setApplicationStatus = async (application_id, status, note = '') => {
    try {
      const res = await fetch(`${API}/api/recruitment/applications/${application_id}/status`, {
        method: 'PUT', headers: jheaders(), credentials: 'include',
        body: JSON.stringify({ status, note })
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Update failed');
      toast.success(`Status -> ${status}`); fetchApplications();
      if (appDetail?.application_id === application_id) setAppDetail(data);
    } catch (err) { toast.error(err.message); }
  };

  const visibleApps = applications.filter(a => {
    if (!searchTerm) return true;
    const s = searchTerm.toLowerCase();
    return (a.candidate_name || '').toLowerCase().includes(s)
      || (a.email || '').toLowerCase().includes(s)
      || (a.phone || '').includes(s)
      || (a.job_title || '').toLowerCase().includes(s);
  });

  if (!isHRorAdmin) {
    return (
      <div className="p-6">
        <Card><CardContent className="py-10 text-center text-slate-500">
          <Briefcase className="w-10 h-10 mx-auto mb-2 text-slate-300" />
          Only HR / Super Admin can access the Recruitment module.
        </CardContent></Card>
      </div>
    );
  }

  return (
    <div className="p-4 sm:p-6 space-y-4" data-testid="recruitment-page">
      <div className="flex flex-col md:flex-row items-start md:items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <Briefcase className="w-6 h-6 text-[#DC2626]" /> Recruitment
          </h1>
          <p className="text-sm text-slate-500">Post jobs, share QR/links, collect biodata, export Excel.</p>
        </div>
        <Button className="bg-[#DC2626] hover:bg-[#B91C1C] text-white" onClick={() => setJobDialogOpen(true)} data-testid="create-job-btn">
          <Plus className="w-4 h-4 mr-1.5" /> New Job Posting
        </Button>
      </div>

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList>
          <TabsTrigger value="jobs" data-testid="tab-jobs"><Briefcase className="w-4 h-4 mr-1.5" /> Job Postings ({jobs.length})</TabsTrigger>
          <TabsTrigger value="applications" data-testid="tab-applications"><FileText className="w-4 h-4 mr-1.5" /> Applications ({applications.length})</TabsTrigger>
        </TabsList>

        <TabsContent value="jobs" className="space-y-3">
          {loading ? (
            <div className="flex justify-center py-12"><Loader2 className="animate-spin text-[#DC2626] w-8 h-8" /></div>
          ) : jobs.length === 0 ? (
            <Card><CardContent className="py-10 text-center text-slate-400">No jobs yet. Click "New Job Posting" to start.</CardContent></Card>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
              {jobs.map(j => (
                <Card key={j.job_id} className="border-slate-200" data-testid={`job-card-${j.job_code}`}>
                  <CardHeader className="pb-2">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <CardTitle className="text-base truncate">{j.title}</CardTitle>
                        <p className="text-xs text-slate-500 mt-0.5">{j.department || '—'} · {j.designation || '—'}</p>
                      </div>
                      <Badge className={j.status === 'active' ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-200 text-slate-600'}>{j.status}</Badge>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-2">
                    <div className="flex flex-wrap gap-1.5 text-[11px]">
                      <Badge variant="outline">{j.category}</Badge>
                      <Badge variant="outline">Code: {j.job_code}</Badge>
                      <Badge variant="outline">{j.vacancies} vac.</Badge>
                      {j.min_experience_years > 0 && <Badge variant="outline">{j.min_experience_years}+ yrs</Badge>}
                    </div>
                    {j.deadline && <p className="text-xs text-slate-500">Deadline: {j.deadline}</p>}
                    <p className="text-xs text-slate-600"><span className="font-semibold">{j.applications_count}</span> application(s)</p>
                    <div className="flex flex-wrap gap-1.5 pt-2 border-t">
                      <Button size="sm" variant="outline" onClick={() => setQrJob(j)} data-testid={`qr-btn-${j.job_code}`}>
                        <QrCode className="w-3.5 h-3.5 mr-1" /> QR / Link
                      </Button>
                      <Button size="sm" variant="outline" onClick={() => { setFilters({ ...filters, job_code: j.job_code }); setTab('applications'); }} data-testid={`view-apps-${j.job_code}`}>
                        <Eye className="w-3.5 h-3.5 mr-1" /> Apps
                      </Button>
                      <Button size="sm" variant="outline" onClick={() => handleToggleJobStatus(j)} data-testid={`toggle-status-${j.job_code}`}>
                        {j.status === 'active' ? 'Close' : 'Reopen'}
                      </Button>
                      <Button size="sm" variant="ghost" className="text-red-600 hover:bg-red-50 ml-auto" onClick={() => handleDeleteJob(j.job_id)} data-testid={`delete-job-${j.job_code}`}>
                        <Trash2 className="w-3.5 h-3.5" />
                      </Button>
                    </div>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </TabsContent>

        <TabsContent value="applications" className="space-y-3">
          <Card><CardContent className="p-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-5 gap-2">
              <div className="relative">
                <Search className="w-4 h-4 absolute left-2 top-2.5 text-slate-400" />
                <Input placeholder="Search candidate / email / phone" value={searchTerm} onChange={(e) => setSearchTerm(e.target.value)} className="pl-8" data-testid="apps-search" />
              </div>
              <Select value={filters.job_code || 'all'} onValueChange={(v) => setFilters({ ...filters, job_code: v === 'all' ? '' : v })}>
                <SelectTrigger data-testid="filter-job"><SelectValue placeholder="All jobs" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All jobs</SelectItem>
                  {jobs.map(j => <SelectItem key={j.job_code} value={j.job_code}>{j.title} ({j.job_code})</SelectItem>)}
                </SelectContent>
              </Select>
              <Select value={filters.category || 'all'} onValueChange={(v) => setFilters({ ...filters, category: v === 'all' ? '' : v })}>
                <SelectTrigger data-testid="filter-category"><SelectValue placeholder="All categories" /></SelectTrigger>
                <SelectContent><SelectItem value="all">All categories</SelectItem>{CATEGORIES.map(c => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
              </Select>
              <Select value={filters.status || 'all'} onValueChange={(v) => setFilters({ ...filters, status: v === 'all' ? '' : v })}>
                <SelectTrigger data-testid="filter-status"><SelectValue placeholder="All status" /></SelectTrigger>
                <SelectContent><SelectItem value="all">All status</SelectItem>{Object.keys(STATUS_BADGES).map(s => <SelectItem key={s} value={s}>{STATUS_BADGES[s].label}</SelectItem>)}</SelectContent>
              </Select>
              <Button variant="outline" onClick={downloadExcel} data-testid="export-excel-btn">
                <Download className="w-4 h-4 mr-1.5" /> Export Excel
              </Button>
            </div>
          </CardContent></Card>

          <Card><CardContent className="p-0 overflow-x-auto">
            {visibleApps.length === 0 ? (
              <div className="py-12 text-center text-slate-400">No applications match the filters.</div>
            ) : (
              <Table>
                <TableHeader><TableRow>
                  <TableHead>Candidate</TableHead><TableHead>Post</TableHead><TableHead>Department</TableHead>
                  <TableHead>Contact</TableHead><TableHead>Submitted</TableHead><TableHead>Status</TableHead><TableHead className="text-right">Actions</TableHead>
                </TableRow></TableHeader>
                <TableBody>
                  {visibleApps.map(a => {
                    const sb = STATUS_BADGES[a.status] || { label: a.status, cls: 'bg-slate-100' };
                    return (
                      <TableRow key={a.application_id} data-testid={`app-row-${a.application_id}`}>
                        <TableCell><p className="font-medium">{a.candidate_name}</p><p className="text-[11px] text-slate-500">{a.application_id}</p></TableCell>
                        <TableCell><div>{a.job_title}</div><Badge variant="outline" className="mt-1 text-[10px]">{a.category}</Badge></TableCell>
                        <TableCell>{a.department || '—'}</TableCell>
                        <TableCell><p className="text-sm">{a.email}</p><p className="text-xs text-slate-500">{a.phone}</p></TableCell>
                        <TableCell>{a.created_at?.slice(0, 10)}</TableCell>
                        <TableCell><Badge className={sb.cls}>{sb.label}</Badge></TableCell>
                        <TableCell className="text-right">
                          <Button size="sm" variant="ghost" onClick={() => setAppDetail(a)} data-testid={`view-app-${a.application_id}`}><Eye className="w-4 h-4" /></Button>
                          {a.status === 'submitted' && (<>
                            <Button size="sm" variant="ghost" className="text-emerald-600" title="Shortlist" onClick={() => setApplicationStatus(a.application_id, 'shortlisted')} data-testid={`shortlist-${a.application_id}`}><CheckCircle className="w-4 h-4" /></Button>
                            <Button size="sm" variant="ghost" className="text-red-600" title="Reject" onClick={() => setApplicationStatus(a.application_id, 'rejected')} data-testid={`reject-${a.application_id}`}><XCircle className="w-4 h-4" /></Button>
                          </>)}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            )}
          </CardContent></Card>
        </TabsContent>
      </Tabs>

      {/* Create Job Dialog */}
      <Dialog open={jobDialogOpen} onOpenChange={setJobDialogOpen}>
        <DialogContent className="max-w-2xl max-h-[90vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Create Job Posting</DialogTitle>
            <DialogDescription>Once created, share the link or QR. Biodata format auto-switches by category.</DialogDescription>
          </DialogHeader>
          <form onSubmit={handleCreateJob} className="space-y-3 mt-2">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div><Label>Title *</Label><Input value={jobForm.title} onChange={(e) => setJobForm({ ...jobForm, title: e.target.value })} placeholder="e.g. Assistant Professor — Computer Science" data-testid="job-title-input" /></div>
              <div>
                <Label>Category *</Label>
                <Select value={jobForm.category} onValueChange={(v) => setJobForm({ ...jobForm, category: v })}>
                  <SelectTrigger data-testid="job-category-select"><SelectValue /></SelectTrigger>
                  <SelectContent>{CATEGORIES.map(c => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
                </Select>
                <p className="text-[11px] text-slate-500 mt-1">{jobForm.category === 'Teaching' ? 'Uses Teaching biodata format.' : 'Uses Non-Teaching biodata format.'}</p>
              </div>
              <div><Label>Department</Label><Input value={jobForm.department} onChange={(e) => setJobForm({ ...jobForm, department: e.target.value })} placeholder="Computer Science" data-testid="job-dept-input" /></div>
              <div><Label>Designation</Label><Input value={jobForm.designation} onChange={(e) => setJobForm({ ...jobForm, designation: e.target.value })} placeholder="Assistant Professor / Lecturer / Clerk" data-testid="job-designation-input" /></div>
              <div><Label>Vacancies</Label><Input type="number" min="1" value={jobForm.vacancies} onChange={(e) => setJobForm({ ...jobForm, vacancies: e.target.value })} data-testid="job-vacancies-input" /></div>
              <div><Label>Min. Experience (yrs)</Label><Input type="number" min="0" step="0.5" value={jobForm.min_experience_years} onChange={(e) => setJobForm({ ...jobForm, min_experience_years: e.target.value })} data-testid="job-exp-input" /></div>
              <div><Label>Pay Scale</Label><Input value={jobForm.pay_scale} onChange={(e) => setJobForm({ ...jobForm, pay_scale: e.target.value })} placeholder="As per AICTE/DBATU norms" data-testid="job-pay-input" /></div>
              <div><Label>Application Deadline</Label><Input type="date" value={jobForm.deadline} onChange={(e) => setJobForm({ ...jobForm, deadline: e.target.value })} data-testid="job-deadline-input" /></div>
              <div className="md:col-span-2">
                <Label>Assigned HOD (Phase 2 routing)</Label>
                <Select value={jobForm.assigned_hod_employee_id || 'none'} onValueChange={(v) => setJobForm({ ...jobForm, assigned_hod_employee_id: v === 'none' ? '' : v })}>
                  <SelectTrigger data-testid="job-hod-select"><SelectValue placeholder="Select HOD (optional for now)" /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="none">— None —</SelectItem>
                    {employees.filter(e => ['hod', 'principal', 'director'].includes(e.role) || (e.designation || '').toLowerCase().includes('head')).map(e => (
                      <SelectItem key={e.employee_id} value={e.employee_id}>{e.first_name} {e.last_name} ({e.designation || e.role})</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="md:col-span-2"><Label>Eligibility (norms)</Label><Textarea rows={2} value={jobForm.eligibility} onChange={(e) => setJobForm({ ...jobForm, eligibility: e.target.value })} placeholder="M.Tech / Ph.D. in CS, NET/SET preferred, as per AICTE/DTE/DBATU/MSBTE norms" data-testid="job-eligibility-input" /></div>
              <div className="md:col-span-2"><Label>Description / Notes</Label><Textarea rows={3} value={jobForm.description} onChange={(e) => setJobForm({ ...jobForm, description: e.target.value })} placeholder="Optional public-facing details" data-testid="job-description-input" /></div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button type="button" variant="outline" onClick={() => setJobDialogOpen(false)}>Cancel</Button>
              <Button type="submit" className="bg-[#DC2626] hover:bg-[#B91C1C] text-white" disabled={creatingJob} data-testid="submit-job-btn">
                {creatingJob ? <Loader2 className="w-4 h-4 animate-spin mr-1.5" /> : <Plus className="w-4 h-4 mr-1.5" />} Create & Generate Link
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      {/* QR / Link Dialog */}
      <Dialog open={!!qrJob} onOpenChange={(o) => !o && setQrJob(null)}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>Share Application Link</DialogTitle>
            <DialogDescription>{qrJob?.title} · code <span className="font-mono">{qrJob?.job_code}</span></DialogDescription>
          </DialogHeader>
          {qrJob && (
            <div className="space-y-3 mt-2">
              <div className="flex justify-center bg-slate-50 p-4 rounded-lg">
                <img src={`${API}/api/recruitment/public/jobs/${qrJob.job_code}/qr`} alt={`QR for ${qrJob.title}`} className="w-56 h-56 object-contain" data-testid="qr-image" />
              </div>
              <div className="space-y-1.5">
                <Label>Public Application URL</Label>
                <div className="flex gap-1.5">
                  <Input readOnly value={qrJob.apply_url} className="font-mono text-xs" data-testid="apply-url" />
                  <Button size="sm" variant="outline" onClick={() => copyToClipboard(qrJob.apply_url)} data-testid="copy-url-btn"><Copy className="w-4 h-4" /></Button>
                  <Button size="sm" variant="outline" onClick={() => window.open(qrJob.apply_url, '_blank')} data-testid="open-url-btn"><ExternalLink className="w-4 h-4" /></Button>
                </div>
              </div>
              <div className="flex gap-2">
                <Button onClick={() => downloadQR(qrJob.job_code, qrJob.title)} className="flex-1" variant="outline" data-testid="download-qr-btn"><Download className="w-4 h-4 mr-1.5" /> Download QR PNG</Button>
                <Button onClick={() => copyToClipboard(qrJob.apply_url)} className="flex-1 bg-[#DC2626] hover:bg-[#B91C1C] text-white"><Link2 className="w-4 h-4 mr-1.5" /> Copy Link</Button>
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>

      {/* Application Detail Dialog */}
      <Dialog open={!!appDetail} onOpenChange={(o) => !o && setAppDetail(null)}>
        <DialogContent className="max-w-3xl max-h-[90vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{appDetail?.candidate_name}</DialogTitle>
            <DialogDescription>{appDetail?.job_title} · {appDetail?.category} · {appDetail?.application_id}</DialogDescription>
          </DialogHeader>
          {appDetail && (
            <div className="space-y-3 mt-2 text-sm">
              <div className="grid grid-cols-2 gap-3">
                <div><span className="text-slate-500">Email:</span> {appDetail.email}</div>
                <div><span className="text-slate-500">Phone:</span> {appDetail.phone}</div>
                <div><span className="text-slate-500">Department:</span> {appDetail.department || '—'}</div>
                <div><span className="text-slate-500">Designation:</span> {appDetail.designation || '—'}</div>
                <div><span className="text-slate-500">Status:</span> <Badge className={STATUS_BADGES[appDetail.status]?.cls}>{STATUS_BADGES[appDetail.status]?.label || appDetail.status}</Badge></div>
                <div><span className="text-slate-500">Submitted:</span> {appDetail.created_at?.slice(0, 10)}</div>
              </div>
              {appDetail.biodata && (<div className="border rounded p-3 space-y-2 bg-slate-50"><p className="font-semibold text-slate-700">Biodata</p><BiodataView bio={appDetail.biodata} schema={appDetail.schema} /></div>)}
              <div className="flex flex-wrap gap-2 pt-3 border-t">
                {appDetail.status !== 'shortlisted' && (<Button size="sm" className="bg-amber-500 hover:bg-amber-600 text-white" onClick={() => setApplicationStatus(appDetail.application_id, 'shortlisted')}>Shortlist</Button>)}
                {appDetail.status !== 'rejected' && (<Button size="sm" variant="outline" className="text-red-600 border-red-300" onClick={() => setApplicationStatus(appDetail.application_id, 'rejected')}>Reject</Button>)}
                {appDetail.status !== 'hired' && (<Button size="sm" className="bg-emerald-600 hover:bg-emerald-700 text-white ml-auto" onClick={() => setApplicationStatus(appDetail.application_id, 'hired')}>Mark Hired</Button>)}
              </div>
              {appDetail.stage_history?.length > 0 && (
                <div className="border-t pt-2">
                  <p className="font-semibold text-slate-700 mb-1">Stage History</p>
                  <ul className="text-xs space-y-1">
                    {appDetail.stage_history.map((s, i) => (
                      <li key={i}><span className="font-mono">{s.at?.slice(0, 16).replace('T', ' ')}</span> — <Badge variant="outline" className="text-[10px]">{s.stage}</Badge> {s.by_name && <span>by {s.by_name}</span>} {s.note && <span>· {s.note}</span>}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}

function BiodataView({ bio, schema }) {
  if (!bio) return null;
  const fields = [
    ['Address', bio.address], ['Religion', bio.religion], ['Cast', bio.cast], ['Category', bio.caste_category],
    ['Post Applied', bio.post_applied], ['Department', bio.department],
    ['Teaching Exp (yrs)', bio.teaching_experience_years], ['Industrial Exp (yrs)', bio.industrial_experience_years],
    ['Total Experience', bio.total_experience],
    ['Current Salary', bio.current_salary], ['Expected Salary', bio.expected_salary],
    ['Date', bio.application_date], ['Place', bio.application_place],
  ];
  return (
    <div className="grid grid-cols-2 gap-y-1.5 gap-x-3">
      {fields.filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => (<div key={k}><span className="text-slate-500">{k}:</span> {String(v)}</div>))}
      {schema === 'teaching' && (<>
        {bio.area_of_specialization && <div className="col-span-2"><span className="text-slate-500">Specialization:</span> {bio.area_of_specialization}</div>}
        {bio.subjects_diploma && <div className="col-span-2"><span className="text-slate-500">Subjects (Diploma):</span> {bio.subjects_diploma}</div>}
        {bio.subjects_graduate && <div className="col-span-2"><span className="text-slate-500">Subjects (Graduate):</span> {bio.subjects_graduate}</div>}
        {bio.phd_status && <div><span className="text-slate-500">Ph.D.:</span> {bio.phd_status}</div>}
        {bio.books_published !== undefined && <div><span className="text-slate-500">Books:</span> {bio.books_published}</div>}
        {bio.intl_journal_papers !== undefined && <div><span className="text-slate-500">Intl Papers:</span> {bio.intl_journal_papers}</div>}
        {bio.natl_journal_papers !== undefined && <div><span className="text-slate-500">Natl Papers:</span> {bio.natl_journal_papers}</div>}
        {bio.conference_papers !== undefined && <div><span className="text-slate-500">Conf Papers:</span> {bio.conference_papers}</div>}
        {bio.projects && <div className="col-span-2"><span className="text-slate-500">Projects:</span> {bio.projects}</div>}
        {bio.patents && <div className="col-span-2"><span className="text-slate-500">Patents:</span> {bio.patents}</div>}
      </>)}
      {Array.isArray(bio.qualifications) && bio.qualifications.length > 0 && (
        <div className="col-span-2 mt-2">
          <p className="text-slate-500 mb-1">Qualifications</p>
          <div className="overflow-x-auto"><table className="w-full text-xs border">
            <thead className="bg-slate-100"><tr><th className="border p-1">Degree</th><th className="border p-1">Board</th><th className="border p-1">Year</th><th className="border p-1">%</th><th className="border p-1">College</th><th className="border p-1">Class</th></tr></thead>
            <tbody>{bio.qualifications.map((q, i) => (<tr key={i}><td className="border p-1">{q.degree_branch}</td><td className="border p-1">{q.university_board}</td><td className="border p-1">{q.year_of_passing}</td><td className="border p-1">{q.marks_percent}</td><td className="border p-1">{q.college_name}</td><td className="border p-1">{q.class}</td></tr>))}</tbody>
          </table></div>
        </div>
      )}
      {Array.isArray(bio.employment_history) && bio.employment_history.length > 0 && (
        <div className="col-span-2 mt-2">
          <p className="text-slate-500 mb-1">Employment History</p>
          <div className="overflow-x-auto"><table className="w-full text-xs border">
            <thead className="bg-slate-100"><tr><th className="border p-1">Employer</th><th className="border p-1">Designation</th><th className="border p-1">From</th><th className="border p-1">To</th><th className="border p-1">Salary</th><th className="border p-1">Reason</th></tr></thead>
            <tbody>{bio.employment_history.map((e, i) => (<tr key={i}><td className="border p-1">{e.employer}</td><td className="border p-1">{e.designation}</td><td className="border p-1">{e.from_date}</td><td className="border p-1">{e.to_date}</td><td className="border p-1">{e.gross_salary}</td><td className="border p-1">{e.reason_for_leaving}</td></tr>))}</tbody>
          </table></div>
        </div>
      )}
      {schema !== 'teaching' && bio.remarks && (<div className="col-span-2 mt-2"><span className="text-slate-500">Remarks:</span> {bio.remarks}</div>)}
    </div>
  );
}

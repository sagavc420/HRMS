import React, { useState, useEffect, useCallback } from 'react';
import { useOutletContext } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Badge } from '../components/ui/badge';
import { Textarea } from '../components/ui/textarea';
import { Progress } from '../components/ui/progress';
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription
} from '../components/ui/dialog';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue
} from '../components/ui/select';
import { Slider } from '../components/ui/slider';
import {
  Briefcase, MapPin, Users, CalendarDays, Plus, ArrowLeft, ArrowRight,
  Mail, Phone, Search, CheckCircle, XCircle, GraduationCap, BookOpen,
  Award, Star, Loader2, Trash2, FileText, ChevronRight, UserPlus
} from 'lucide-react';
import { toast } from 'sonner';

import { API_BASE as API } from '../lib/apiBase';
const h = () => {
  const t = localStorage.getItem('hrms-token');
  return t ? { 'Authorization': `Bearer ${t}`, 'Content-Type': 'application/json' } : {};
};

const STAGES = ['Applied', 'Screening', 'Credential_Review', 'Demo_Lecture', 'Interview', 'Offer', 'Hired'];
const STAGE_LABELS = { Applied: 'Applied', Screening: 'Screening', Credential_Review: 'Credential Review', Demo_Lecture: 'Demo Lecture', Interview: 'Interview', Offer: 'Offer', Hired: 'Hired' };

const REQ_BADGES = {
  'UGC NET': { bg: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-400', icon: '✓' },
  'PhD Required': { bg: 'bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-400' },
  'AICTE Approved': { bg: 'bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-400' },
};

// ======== POSITION CARD ========
function PositionCard({ pos, selected, onClick }) {
  const isSelected = selected?.position_id === pos.position_id;
  return (
    <div
      onClick={onClick}
      className={`p-4 rounded-lg cursor-pointer transition-all border ${isSelected ? 'border-blue-500 bg-blue-50 dark:bg-blue-900/20 shadow-sm' : 'border-slate-200 dark:border-slate-700 hover:border-slate-300 bg-white dark:bg-slate-800'}`}
      data-testid={`pos-card-${pos.position_id}`}
    >
      <div className="flex items-start justify-between mb-2">
        <h3 className="font-semibold text-sm text-slate-900 dark:text-white leading-tight">{pos.title}</h3>
        <Badge className={`text-[10px] ${pos.status === 'Open' ? 'bg-blue-100 text-blue-700' : 'bg-slate-200 text-slate-600'}`}>{pos.status}</Badge>
      </div>
      <div className="space-y-1 text-xs text-slate-500">
        <div className="flex items-center gap-1.5"><MapPin className="w-3 h-3" /> {pos.entity_name} &middot; {pos.department}</div>
        <div className="flex items-center gap-1.5"><Users className="w-3 h-3" /> {pos.candidates_count} candidates &middot; {pos.vacancies} vacancy</div>
        <div className="flex items-center gap-1.5"><CalendarDays className="w-3 h-3" /> {pos.deadline || 'No deadline'}</div>
      </div>
      {pos.requirements?.length > 0 && (
        <div className="flex flex-wrap gap-1 mt-2">
          {pos.requirements.map((r, i) => {
            const cfg = REQ_BADGES[r] || { bg: 'bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-400' };
            return <span key={i} className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-medium ${cfg.bg}`}>{cfg.icon && <span>{cfg.icon}</span>}{r}</span>;
          })}
        </div>
      )}
    </div>
  );
}

// ======== PIPELINE INDICATOR ========
function Pipeline({ currentStage, rejected }) {
  const activeIdx = STAGES.indexOf(currentStage);
  return (
    <div className="flex items-center gap-0.5 overflow-x-auto" data-testid="pipeline-indicator">
      {STAGES.map((stage, i) => {
        const isActive = i === activeIdx && !rejected;
        const isCompleted = i < activeIdx && !rejected;
        return (
          <React.Fragment key={stage}>
            {i > 0 && <ChevronRight className="w-3.5 h-3.5 text-slate-300 shrink-0" />}
            <div className={`flex items-center gap-1 px-2.5 py-1.5 rounded-full text-xs font-medium whitespace-nowrap transition-colors ${
              rejected && i === activeIdx ? 'bg-red-500 text-white' :
              isActive ? 'bg-blue-600 text-white' :
              isCompleted ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-400' :
              'bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400'
            }`}>
              {isCompleted && <CheckCircle className="w-3 h-3" />}
              {rejected && i === activeIdx && <XCircle className="w-3 h-3" />}
              {STAGE_LABELS[stage]}
            </div>
          </React.Fragment>
        );
      })}
    </div>
  );
}

// ======== ACADEMIC CREDENTIALS CARD ========
function AcademicCredentialsCard({ cred }) {
  if (!cred) return null;
  return (
    <Card className="border-slate-200 dark:border-slate-700" data-testid="credentials-card">
      <CardHeader className="pb-3">
        <CardTitle className="text-sm flex items-center gap-2"><GraduationCap className="w-4 h-4 text-blue-600" /> Academic Credentials</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid grid-cols-2 gap-3">
          <div>
            <p className="text-[10px] font-bold text-slate-400 uppercase tracking-wider">Highest Qualification</p>
            <p className="text-sm font-medium text-slate-900 dark:text-white">{cred.highest_qualification || '—'}</p>
          </div>
          <div>
            <p className="text-[10px] font-bold text-slate-400 uppercase tracking-wider">PhD Status</p>
            <p className="text-sm font-semibold text-slate-900 dark:text-white">{cred.phd_status || 'None'}</p>
          </div>
          <div>
            <p className="text-[10px] font-bold text-slate-400 uppercase tracking-wider">Experience</p>
            <p className="text-sm font-medium text-slate-900 dark:text-white">{cred.experience_years || 0} years</p>
          </div>
          <div>
            <p className="text-[10px] font-bold text-slate-400 uppercase tracking-wider">Publications</p>
            <p className="text-sm font-semibold text-slate-900 dark:text-white">{cred.publications || 0}</p>
          </div>
        </div>
        {cred.certifications?.length > 0 && (
          <div>
            <p className="text-[10px] font-bold text-slate-400 uppercase tracking-wider mb-1.5">Certifications & Approvals</p>
            <div className="flex flex-wrap gap-1">
              {cred.certifications.map((c, i) => {
                const cfg = REQ_BADGES[c] || { bg: 'bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-400' };
                return <span key={i} className={`inline-flex items-center gap-0.5 px-2 py-0.5 rounded text-xs font-medium ${cfg.bg}`}>{cfg.icon && <span>{cfg.icon}</span>}{c}</span>;
              })}
            </div>
          </div>
        )}
        {cred.specializations?.length > 0 && (
          <div>
            <p className="text-[10px] font-bold text-slate-400 uppercase tracking-wider mb-1.5">Specializations</p>
            <div className="flex flex-wrap gap-1">
              {cred.specializations.map((s, i) => (
                <span key={i} className="px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-700 text-xs text-slate-600 dark:text-slate-400">{s}</span>
              ))}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

// ======== DEMO LECTURE FEEDBACK CARD ========
function DemoLectureCard({ candidateId, evaluations, onRefresh }) {
  const [evalOpen, setEvalOpen] = useState(false);
  return (
    <Card className="border-slate-200 dark:border-slate-700" data-testid="demo-lecture-card">
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-sm flex items-center gap-2"><BookOpen className="w-4 h-4 text-amber-600" /> Demo Lecture Feedback</CardTitle>
          <Button variant="outline" size="sm" className="text-xs" onClick={() => setEvalOpen(true)} data-testid="btn-add-eval">
            <Star className="w-3 h-3 mr-1" /> Add Evaluation
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        {(!evaluations || evaluations.length === 0) ? (
          <div className="text-center py-6 text-slate-400">
            <BookOpen className="w-8 h-8 mx-auto mb-2 opacity-40" />
            <p className="text-sm">No demo lecture evaluations yet</p>
          </div>
        ) : (
          <div className="space-y-3">
            {evaluations.map(ev => {
              const scores = ev.scores || {};
              const avg = Object.values(scores).filter(v => v > 0).reduce((a, b) => a + b, 0) / Math.max(Object.values(scores).filter(v => v > 0).length, 1);
              return (
                <div key={ev.evaluation_id} className="p-3 bg-slate-50 dark:bg-slate-800 rounded-lg" data-testid={`eval-${ev.evaluation_id}`}>
                  <div className="flex items-center justify-between mb-2">
                    <p className="text-sm font-medium">{ev.evaluator_name}</p>
                    <Badge className="bg-amber-100 text-amber-700 text-xs">{avg.toFixed(1)}/5</Badge>
                  </div>
                  <div className="grid grid-cols-5 gap-2 text-xs">
                    {[['Topic', scores.topic_knowledge], ['Presentation', scores.presentation], ['Interaction', scores.interaction], ['Pedagogy', scores.pedagogy], ['Overall', scores.overall]].map(([l, v]) => (
                      <div key={l} className="text-center">
                        <Progress value={(v || 0) * 20} className="h-1.5 mb-1" />
                        <p className="text-slate-500">{l}</p>
                        <p className="font-bold">{v || 0}/5</p>
                      </div>
                    ))}
                  </div>
                  {ev.comments && <p className="text-xs text-slate-500 mt-2 italic">"{ev.comments}"</p>}
                </div>
              );
            })}
          </div>
        )}
      </CardContent>
      <AddEvaluationDialog candidateId={candidateId} open={evalOpen} onClose={() => setEvalOpen(false)} onDone={onRefresh} />
    </Card>
  );
}

// ======== ADD EVALUATION DIALOG ========
function AddEvaluationDialog({ candidateId, open, onClose, onDone }) {
  const [scores, setScores] = useState({ topic_knowledge: 3, presentation: 3, interaction: 3, pedagogy: 3, overall: 3 });
  const [comments, setComments] = useState('');
  const [saving, setSaving] = useState(false);

  const handleSave = async () => {
    setSaving(true);
    try {
      const res = await fetch(`${API}/api/ats/evaluations`, {
        method: 'POST', headers: h(), body: JSON.stringify({ candidate_id: candidateId, scores, comments })
      });
      if (!res.ok) throw new Error((await res.json()).detail);
      toast.success('Evaluation added');
      onDone(); onClose();
    } catch (e) { toast.error(e.message); }
    finally { setSaving(false); }
  };

  return (
    <Dialog open={open} onOpenChange={onClose}>
      <DialogContent className="max-w-md" data-testid="eval-dialog">
        <DialogHeader>
          <DialogTitle>Demo Lecture Evaluation</DialogTitle>
          <DialogDescription>Rate the candidate's demo lecture performance (1-5)</DialogDescription>
        </DialogHeader>
        <div className="space-y-4 mt-2">
          {[['Topic Knowledge', 'topic_knowledge'], ['Presentation Skills', 'presentation'], ['Student Interaction', 'interaction'], ['Pedagogy & Methodology', 'pedagogy'], ['Overall Impression', 'overall']].map(([label, key]) => (
            <div key={key} className="space-y-1">
              <div className="flex justify-between text-sm"><span>{label}</span><span className="font-bold">{scores[key]}/5</span></div>
              <Slider value={[scores[key]]} onValueChange={([v]) => setScores(s => ({ ...s, [key]: v }))} max={5} min={1} step={1} />
            </div>
          ))}
          <div><Label>Comments</Label><Textarea value={comments} onChange={e => setComments(e.target.value)} rows={2} placeholder="Feedback..." /></div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={onClose}>Cancel</Button>
            <Button onClick={handleSave} disabled={saving} data-testid="btn-save-eval">
              {saving ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : null}Submit Evaluation
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

// ======== ADD POSITION DIALOG ========
function AddPositionDialog({ open, onClose, onSaved, entities, departments, entityId }) {
  const [form, setForm] = useState({ title: '', entity_id: entityId || '', department: '', vacancies: 1, deadline: '', min_experience: 0, description: '', requirements: [] });
  const [reqInput, setReqInput] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => { if (entityId) setForm(f => ({ ...f, entity_id: entityId })); }, [entityId, open]);

  const addReq = () => { if (reqInput.trim()) { setForm(f => ({ ...f, requirements: [...f.requirements, reqInput.trim()] })); setReqInput(''); } };
  const removeReq = (i) => setForm(f => ({ ...f, requirements: f.requirements.filter((_, idx) => idx !== i) }));
  const set = (k, v) => setForm(f => ({ ...f, [k]: v }));
  const filteredDepts = departments.filter(d => !form.entity_id || d.entity_id === form.entity_id);

  const handleSave = async () => {
    if (!form.title || !form.department) { toast.error('Title and department are required'); return; }
    setSaving(true);
    try {
      const res = await fetch(`${API}/api/ats/positions`, { method: 'POST', headers: h(), body: JSON.stringify(form) });
      if (!res.ok) throw new Error((await res.json()).detail);
      toast.success('Position created');
      onSaved(); onClose();
    } catch (e) { toast.error(e.message); }
    finally { setSaving(false); }
  };

  return (
    <Dialog open={open} onOpenChange={onClose}>
      <DialogContent className="max-w-lg max-h-[90vh] overflow-y-auto" data-testid="add-position-dialog">
        <DialogHeader><DialogTitle>Create Open Position</DialogTitle><DialogDescription>Define a new job posting for your institute.</DialogDescription></DialogHeader>
        <div className="space-y-3 mt-2">
          <div><Label>Position Title *</Label><Input data-testid="input-pos-title" value={form.title} onChange={e => set('title', e.target.value)} placeholder="e.g., Assistant Professor – Computer Science" /></div>
          <div className="grid grid-cols-2 gap-3">
            <div><Label>Institute</Label>
              <Select value={form.entity_id} onValueChange={v => set('entity_id', v)}>
                <SelectTrigger><SelectValue placeholder="Select" /></SelectTrigger>
                <SelectContent>{entities.map(e => <SelectItem key={e.entity_id} value={e.entity_id}>{e.name}</SelectItem>)}</SelectContent>
              </Select>
            </div>
            <div><Label>Department *</Label>
              <Select value={form.department} onValueChange={v => set('department', v)}>
                <SelectTrigger><SelectValue placeholder="Select" /></SelectTrigger>
                <SelectContent>{filteredDepts.map(d => <SelectItem key={d.department_id} value={d.name}>{d.name}</SelectItem>)}</SelectContent>
              </Select>
            </div>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <div><Label>Vacancies</Label><Input type="number" min="1" value={form.vacancies} onChange={e => set('vacancies', parseInt(e.target.value) || 1)} /></div>
            <div><Label>Min Experience</Label><Input type="number" min="0" value={form.min_experience} onChange={e => set('min_experience', parseInt(e.target.value) || 0)} /></div>
            <div><Label>Deadline</Label><Input type="date" value={form.deadline} onChange={e => set('deadline', e.target.value)} /></div>
          </div>
          <div><Label>Description</Label><Textarea value={form.description} onChange={e => set('description', e.target.value)} rows={2} /></div>
          <div>
            <Label>Requirements / Badges</Label>
            <div className="flex gap-2 mt-1">
              <Input value={reqInput} onChange={e => setReqInput(e.target.value)} onKeyDown={e => e.key === 'Enter' && (e.preventDefault(), addReq())} placeholder="e.g., UGC NET, PhD Required" className="flex-1" />
              <Button variant="outline" size="sm" onClick={addReq}>Add</Button>
            </div>
            <div className="flex flex-wrap gap-1 mt-2">
              {['UGC NET', 'PhD Required', 'AICTE Approved'].map(q => (
                <Button key={q} variant="outline" size="sm" className="text-xs h-6" onClick={() => !form.requirements.includes(q) && setForm(f => ({ ...f, requirements: [...f.requirements, q] }))}>{q}</Button>
              ))}
            </div>
            {form.requirements.length > 0 && (
              <div className="flex flex-wrap gap-1 mt-2">
                {form.requirements.map((r, i) => (
                  <Badge key={i} variant="secondary" className="gap-1 cursor-pointer" onClick={() => removeReq(i)}>{r} <XCircle className="w-3 h-3" /></Badge>
                ))}
              </div>
            )}
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={onClose}>Cancel</Button>
            <Button onClick={handleSave} disabled={saving} data-testid="btn-save-position">{saving ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : null}Create Position</Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

// ======== ADD CANDIDATE DIALOG ========
function AddCandidateDialog({ positionId, open, onClose, onDone }) {
  const [form, setForm] = useState({ name: '', email: '', phone: '', academic_credentials: { highest_qualification: '', phd_status: 'None', experience_years: 0, publications: 0, certifications: [], specializations: [] } });
  const [certInput, setCertInput] = useState('');
  const [specInput, setSpecInput] = useState('');
  const [saving, setSaving] = useState(false);

  const set = (k, v) => setForm(f => ({ ...f, [k]: v }));
  const setCred = (k, v) => setForm(f => ({ ...f, academic_credentials: { ...f.academic_credentials, [k]: v } }));

  const handleSave = async () => {
    if (!form.name || !form.email) { toast.error('Name and email required'); return; }
    setSaving(true);
    try {
      const res = await fetch(`${API}/api/ats/candidates`, { method: 'POST', headers: h(), body: JSON.stringify({ ...form, position_id: positionId }) });
      if (!res.ok) throw new Error((await res.json()).detail);
      toast.success('Candidate added');
      onDone(); onClose();
    } catch (e) { toast.error(e.message); }
    finally { setSaving(false); }
  };

  return (
    <Dialog open={open} onOpenChange={onClose}>
      <DialogContent className="max-w-lg max-h-[90vh] overflow-y-auto" data-testid="add-candidate-dialog">
        <DialogHeader><DialogTitle>Add Candidate</DialogTitle><DialogDescription>Enter candidate details and academic credentials.</DialogDescription></DialogHeader>
        <div className="space-y-3 mt-2">
          <div className="grid grid-cols-2 gap-3">
            <div><Label>Name *</Label><Input data-testid="input-cand-name" value={form.name} onChange={e => set('name', e.target.value)} /></div>
            <div><Label>Email *</Label><Input type="email" value={form.email} onChange={e => set('email', e.target.value)} /></div>
          </div>
          <div><Label>Phone</Label><Input value={form.phone} onChange={e => set('phone', e.target.value)} /></div>
          <div className="border-t pt-3 space-y-3">
            <h4 className="font-semibold text-sm flex items-center gap-1"><GraduationCap className="w-4 h-4" /> Academic Credentials</h4>
            <div className="grid grid-cols-2 gap-3">
              <div><Label>Highest Qualification</Label><Input value={form.academic_credentials.highest_qualification} onChange={e => setCred('highest_qualification', e.target.value)} placeholder="e.g., PhD, M.Tech" /></div>
              <div><Label>PhD Status</Label>
                <Select value={form.academic_credentials.phd_status} onValueChange={v => setCred('phd_status', v)}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent><SelectItem value="None">None</SelectItem><SelectItem value="Pursuing">Pursuing</SelectItem><SelectItem value="Completed">Completed</SelectItem></SelectContent>
                </Select>
              </div>
              <div><Label>Experience (years)</Label><Input type="number" min="0" value={form.academic_credentials.experience_years} onChange={e => setCred('experience_years', parseInt(e.target.value) || 0)} /></div>
              <div><Label>Publications</Label><Input type="number" min="0" value={form.academic_credentials.publications} onChange={e => setCred('publications', parseInt(e.target.value) || 0)} /></div>
            </div>
            <div>
              <Label>Certifications</Label>
              <div className="flex gap-2 mt-1">
                <Input value={certInput} onChange={e => setCertInput(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); if (certInput.trim()) { setCred('certifications', [...form.academic_credentials.certifications, certInput.trim()]); setCertInput(''); } } }} placeholder="e.g., UGC NET" className="flex-1" />
                <Button variant="outline" size="sm" onClick={() => { if (certInput.trim()) { setCred('certifications', [...form.academic_credentials.certifications, certInput.trim()]); setCertInput(''); } }}>Add</Button>
              </div>
              <div className="flex flex-wrap gap-1 mt-1">
                {['UGC NET', 'UGC SET', 'AICTE Approved', 'B.Ed'].map(q => (
                  <Button key={q} variant="outline" size="sm" className="text-xs h-5" onClick={() => !form.academic_credentials.certifications.includes(q) && setCred('certifications', [...form.academic_credentials.certifications, q])}>{q}</Button>
                ))}
              </div>
              {form.academic_credentials.certifications.length > 0 && <div className="flex flex-wrap gap-1 mt-1">{form.academic_credentials.certifications.map((c, i) => <Badge key={i} variant="secondary" className="gap-1 cursor-pointer text-xs" onClick={() => setCred('certifications', form.academic_credentials.certifications.filter((_, j) => j !== i))}>{c} <XCircle className="w-2.5 h-2.5" /></Badge>)}</div>}
            </div>
            <div>
              <Label>Specializations</Label>
              <div className="flex gap-2 mt-1">
                <Input value={specInput} onChange={e => setSpecInput(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); if (specInput.trim()) { setCred('specializations', [...form.academic_credentials.specializations, specInput.trim()]); setSpecInput(''); } } }} placeholder="e.g., NLP, AI Ethics" className="flex-1" />
                <Button variant="outline" size="sm" onClick={() => { if (specInput.trim()) { setCred('specializations', [...form.academic_credentials.specializations, specInput.trim()]); setSpecInput(''); } }}>Add</Button>
              </div>
              {form.academic_credentials.specializations.length > 0 && <div className="flex flex-wrap gap-1 mt-1">{form.academic_credentials.specializations.map((s, i) => <Badge key={i} variant="secondary" className="gap-1 cursor-pointer text-xs" onClick={() => setCred('specializations', form.academic_credentials.specializations.filter((_, j) => j !== i))}>{s} <XCircle className="w-2.5 h-2.5" /></Badge>)}</div>}
            </div>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={onClose}>Cancel</Button>
            <Button onClick={handleSave} disabled={saving} data-testid="btn-save-candidate">{saving ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : null}Add Candidate</Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

// ======== CANDIDATE DETAIL VIEW ========
function CandidateDetail({ candidate, onBack, onRefresh }) {
  const { user } = useAuth();
  const canAct = ['hr', 'admin', 'super_admin', 'hod', 'principal'].includes(user?.role);
  const [advancing, setAdvancing] = useState(false);
  const [rejectOpen, setRejectOpen] = useState(false);
  const [rejectReason, setRejectReason] = useState('');
  const [rejecting, setRejecting] = useState(false);

  const handleAdvance = async () => {
    setAdvancing(true);
    try {
      const res = await fetch(`${API}/api/ats/candidates/${candidate.candidate_id}/advance`, { method: 'PUT', headers: h() });
      if (!res.ok) throw new Error((await res.json()).detail);
      const d = await res.json();
      toast.success(d.message);
      onRefresh();
    } catch (e) { toast.error(e.message); }
    finally { setAdvancing(false); }
  };

  const handleReject = async () => {
    setRejecting(true);
    try {
      const params = rejectReason ? `?reason=${encodeURIComponent(rejectReason)}` : '';
      const res = await fetch(`${API}/api/ats/candidates/${candidate.candidate_id}/reject${params}`, { method: 'PUT', headers: h() });
      if (!res.ok) throw new Error((await res.json()).detail);
      toast.success('Candidate rejected');
      setRejectOpen(false);
      onRefresh();
    } catch (e) { toast.error(e.message); }
    finally { setRejecting(false); }
  };

  const nextStage = (() => {
    const idx = STAGES.indexOf(candidate.pipeline_stage);
    return idx < STAGES.length - 1 ? STAGE_LABELS[STAGES[idx + 1]] : null;
  })();

  const initials = candidate.name?.split(' ').map(n => n[0]).join('').slice(0, 2).toUpperCase() || '?';

  return (
    <div className="space-y-4" data-testid="candidate-detail">
      <button onClick={onBack} className="flex items-center gap-1 text-sm text-slate-500 hover:text-slate-900 dark:hover:text-white transition-colors" data-testid="btn-back">
        <ArrowLeft className="w-4 h-4" /> Back to Open Positions
      </button>

      {/* Candidate header */}
      <div className="flex items-center gap-4">
        <div className="w-14 h-14 rounded-full bg-blue-600 flex items-center justify-center text-white text-lg font-bold shrink-0">{initials}</div>
        <div className="flex-1">
          <h2 className="text-xl font-bold text-slate-900 dark:text-white">{candidate.name}</h2>
          <div className="flex items-center gap-4 text-sm text-slate-500 mt-0.5">
            {candidate.email && <span className="flex items-center gap-1"><Mail className="w-3.5 h-3.5" /> {candidate.email}</span>}
            {candidate.phone && <span className="flex items-center gap-1"><Phone className="w-3.5 h-3.5" /> {candidate.phone}</span>}
          </div>
        </div>
      </div>

      {/* Pipeline */}
      <Pipeline currentStage={candidate.pipeline_stage} rejected={candidate.rejected} />

      {/* Action buttons */}
      {canAct && !candidate.rejected && candidate.pipeline_stage !== 'Hired' && (
        <div className="flex gap-2">
          <Button variant="destructive" size="sm" onClick={() => setRejectOpen(true)} data-testid="btn-reject">
            <XCircle className="w-4 h-4 mr-1" /> Reject
          </Button>
          {nextStage && (
            <Button size="sm" onClick={handleAdvance} disabled={advancing} data-testid="btn-advance">
              {advancing ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : <ArrowRight className="w-4 h-4 mr-1" />}
              Advance to {nextStage}
            </Button>
          )}
        </div>
      )}
      {candidate.rejected && (
        <Badge className="bg-red-100 text-red-700 text-sm py-1">Rejected {candidate.reject_reason && `— ${candidate.reject_reason}`}</Badge>
      )}
      {candidate.pipeline_stage === 'Hired' && (
        <Badge className="bg-emerald-100 text-emerald-700 text-sm py-1">Candidate Hired</Badge>
      )}

      {/* Details cards */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <AcademicCredentialsCard cred={candidate.academic_credentials} />
        <DemoLectureCard candidateId={candidate.candidate_id} evaluations={candidate.evaluations} onRefresh={onRefresh} />
      </div>

      {/* Stage History */}
      {candidate.stage_history?.length > 0 && (
        <Card>
          <CardHeader className="pb-2"><CardTitle className="text-sm flex items-center gap-2"><FileText className="w-4 h-4" /> Stage History</CardTitle></CardHeader>
          <CardContent>
            <div className="space-y-2">
              {candidate.stage_history.map((s, i) => (
                <div key={i} className="flex items-center gap-3 text-sm">
                  <div className={`w-2 h-2 rounded-full ${s.stage === 'Rejected' ? 'bg-red-500' : s.stage === 'Hired' ? 'bg-emerald-500' : 'bg-blue-500'}`} />
                  <span className="font-medium w-32">{STAGE_LABELS[s.stage] || s.stage}</span>
                  <span className="text-slate-500">{new Date(s.at).toLocaleString('en-IN')}</span>
                  <span className="text-slate-400">by {s.by}</span>
                  {s.reason && <span className="text-red-500 italic text-xs">"{s.reason}"</span>}
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}

      {/* Reject dialog */}
      <Dialog open={rejectOpen} onOpenChange={setRejectOpen}>
        <DialogContent className="max-w-sm" data-testid="reject-dialog">
          <DialogHeader><DialogTitle>Reject Candidate</DialogTitle><DialogDescription>Are you sure you want to reject {candidate.name}?</DialogDescription></DialogHeader>
          <div className="space-y-3 mt-2">
            <div><Label>Reason (optional)</Label><Textarea value={rejectReason} onChange={e => setRejectReason(e.target.value)} rows={2} /></div>
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setRejectOpen(false)}>Cancel</Button>
              <Button variant="destructive" onClick={handleReject} disabled={rejecting} data-testid="btn-confirm-reject">
                {rejecting ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : null}Reject
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

// ======== MAIN COMPONENT ========
export default function Recruitment() {
  const { selectedEntity, entities } = useOutletContext() || {};
  const { user } = useAuth();
  const isHR = ['hr', 'admin', 'super_admin'].includes(user?.role);
  const entityId = selectedEntity?.entity_id || '';

  const [positions, setPositions] = useState([]);
  const [departments, setDepartments] = useState([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [selectedPos, setSelectedPos] = useState(null);
  const [candidates, setCandidates] = useState([]);
  const [selectedCand, setSelectedCand] = useState(null);
  const [candDetail, setCandDetail] = useState(null);
  const [addPosOpen, setAddPosOpen] = useState(false);
  const [addCandOpen, setAddCandOpen] = useState(false);

  const fetchPositions = useCallback(async () => {
    setLoading(true);
    try {
      const ep = entityId ? `?entity_id=${entityId}` : '';
      const [posRes, deptRes] = await Promise.all([
        fetch(`${API}/api/ats/positions${ep}`, { headers: h() }),
        fetch(`${API}/api/departments${ep}`, { headers: h() })
      ]);
      if (posRes.ok) setPositions(await posRes.json());
      if (deptRes.ok) setDepartments(await deptRes.json());
    } catch { toast.error('Failed to load'); }
    finally { setLoading(false); }
  }, [entityId]);

  useEffect(() => { fetchPositions(); }, [fetchPositions]);

  const fetchCandidates = async (posId) => {
    try {
      const res = await fetch(`${API}/api/ats/positions/${posId}/candidates`, { headers: h() });
      if (res.ok) setCandidates(await res.json());
    } catch {}
  };

  const fetchCandidateDetail = async (candId) => {
    try {
      const res = await fetch(`${API}/api/ats/candidates/${candId}`, { headers: h() });
      if (res.ok) setCandDetail(await res.json());
    } catch {}
  };

  useEffect(() => {
    if (selectedPos) fetchCandidates(selectedPos.position_id);
  }, [selectedPos]);

  const handleSelectCandidate = (cand) => {
    setSelectedCand(cand);
    fetchCandidateDetail(cand.candidate_id);
  };

  const handleRefreshCandidateDetail = () => {
    if (selectedCand) fetchCandidateDetail(selectedCand.candidate_id);
    if (selectedPos) fetchCandidates(selectedPos.position_id);
  };

  const filteredPositions = positions.filter(p => {
    if (!search) return true;
    const s = search.toLowerCase();
    return p.title?.toLowerCase().includes(s) || p.department?.toLowerCase().includes(s);
  });

  // ---- Candidate Detail View ----
  if (candDetail) {
    return (
      <div data-testid="recruitment-page">
        <CandidateDetail
          candidate={candDetail}
          onBack={() => { setCandDetail(null); setSelectedCand(null); }}
          onRefresh={handleRefreshCandidateDetail}
        />
      </div>
    );
  }

  return (
    <div className="flex gap-4 h-[calc(100vh-8rem)]" data-testid="recruitment-page">
      {/* LEFT SIDEBAR: Positions */}
      <div className="w-80 shrink-0 flex flex-col bg-slate-50 dark:bg-slate-900 rounded-lg border border-slate-200 dark:border-slate-700 overflow-hidden">
        <div className="p-4 border-b border-slate-200 dark:border-slate-700">
          <div className="flex items-center gap-2 mb-1">
            <Briefcase className="w-5 h-5 text-[#DC2626]" />
            <h2 className="font-bold text-slate-900 dark:text-white">Academic ATS</h2>
          </div>
          <p className="text-[11px] text-slate-500 mb-3">Applicant Tracking with UGC/AICTE credential verification and demo lecture scoring</p>
          <div className="flex items-center justify-between mb-2">
            <span className="text-xs font-bold text-slate-700 dark:text-slate-300 uppercase tracking-wider">Open Positions ({positions.filter(p => p.status === 'Open').length})</span>
            {isHR && (
              <Button variant="ghost" size="sm" className="h-6 text-xs" onClick={() => setAddPosOpen(true)} data-testid="btn-add-position">
                <Plus className="w-3 h-3 mr-0.5" /> New
              </Button>
            )}
          </div>
          <div className="relative">
            <Search className="absolute left-2 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-slate-400" />
            <Input className="pl-7 h-8 text-xs" placeholder="Search positions..." value={search} onChange={e => setSearch(e.target.value)} />
          </div>
        </div>
        <div className="flex-1 overflow-y-auto p-3 space-y-2">
          {loading ? (
            <div className="flex justify-center py-8"><Loader2 className="w-5 h-5 animate-spin text-slate-400" /></div>
          ) : filteredPositions.length === 0 ? (
            <p className="text-center text-xs text-slate-400 py-8">No positions found</p>
          ) : (
            filteredPositions.map(pos => (
              <PositionCard key={pos.position_id} pos={pos} selected={selectedPos} onClick={() => { setSelectedPos(pos); setCandidates([]); fetchCandidates(pos.position_id); }} />
            ))
          )}
        </div>
      </div>

      {/* RIGHT PANEL: Candidates List */}
      <div className="flex-1 overflow-y-auto">
        {!selectedPos ? (
          <div className="flex items-center justify-center h-full text-slate-400">
            <div className="text-center">
              <Briefcase className="w-12 h-12 mx-auto mb-3 opacity-30" />
              <p className="text-sm">Select a position to view candidates</p>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-xl font-bold text-slate-900 dark:text-white">{selectedPos.title}</h2>
                <p className="text-sm text-slate-500">{selectedPos.entity_name} &middot; {selectedPos.department} &middot; {selectedPos.vacancies} vacancies</p>
              </div>
              {isHR && (
                <Button onClick={() => setAddCandOpen(true)} data-testid="btn-add-candidate">
                  <UserPlus className="w-4 h-4 mr-1" /> Add Candidate
                </Button>
              )}
            </div>

            {candidates.length === 0 ? (
              <Card><CardContent className="py-12 text-center text-slate-400">
                <Users className="w-10 h-10 mx-auto mb-3 opacity-40" />
                <p className="text-sm">No candidates yet. Add one to start the pipeline.</p>
              </CardContent></Card>
            ) : (
              <div className="space-y-2">
                {candidates.map(cand => {
                  const initials = cand.name?.split(' ').map(n => n[0]).join('').slice(0, 2).toUpperCase();
                  const cred = cand.academic_credentials || {};
                  return (
                    <Card
                      key={cand.candidate_id}
                      className="cursor-pointer hover:border-blue-400 transition-colors"
                      onClick={() => handleSelectCandidate(cand)}
                      data-testid={`cand-card-${cand.candidate_id}`}
                    >
                      <CardContent className="p-4">
                        <div className="flex items-center gap-4">
                          <div className="w-10 h-10 rounded-full bg-blue-600 flex items-center justify-center text-white text-sm font-bold shrink-0">{initials}</div>
                          <div className="flex-1 min-w-0">
                            <div className="flex items-center gap-2">
                              <h3 className="font-semibold text-slate-900 dark:text-white">{cand.name}</h3>
                              {cand.rejected && <Badge className="bg-red-100 text-red-700 text-[10px]">Rejected</Badge>}
                              {cand.pipeline_stage === 'Hired' && <Badge className="bg-emerald-100 text-emerald-700 text-[10px]">Hired</Badge>}
                            </div>
                            <p className="text-xs text-slate-500 truncate">{cand.email}</p>
                          </div>
                          <div className="text-right shrink-0">
                            <Badge variant="outline" className="text-xs mb-1">{STAGE_LABELS[cand.pipeline_stage] || cand.pipeline_stage}</Badge>
                            <div className="flex gap-1">
                              {cred.phd_status === 'Completed' && <span className="text-[9px] bg-blue-100 text-blue-700 px-1 rounded">PhD</span>}
                              {cred.certifications?.includes('UGC NET') && <span className="text-[9px] bg-emerald-100 text-emerald-700 px-1 rounded">UGC NET</span>}
                            </div>
                          </div>
                        </div>
                      </CardContent>
                    </Card>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Dialogs */}
      <AddPositionDialog open={addPosOpen} onClose={() => setAddPosOpen(false)} onSaved={fetchPositions} entities={entities || []} departments={departments} entityId={entityId} />
      {selectedPos && <AddCandidateDialog positionId={selectedPos.position_id} open={addCandOpen} onClose={() => setAddCandOpen(false)} onDone={() => { fetchCandidates(selectedPos.position_id); fetchPositions(); }} />}
    </div>
  );
}

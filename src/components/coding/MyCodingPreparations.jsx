import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  Bot,
  Building2,
  CheckCircle2,
  Clock,
  Code2,
  MapPin,
  RefreshCw,
} from 'lucide-react';
import { EmptyState, ErrorBanner, LoadingState, PageHeader } from '../ui';
import { API_URL } from './codingApi';
import { ensureAuthToken, getAuthHeaders } from '../../lib/session';
import { extractError } from '../../lib/api';

const STATUS_BADGE = {
  'Not Started': 'bg-white/[0.05] text-white/60 border border-white/10',
  'In Progress': 'bg-amber-500/15 text-amber-300 border border-amber-500/30',
  Completed: 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30',
};

const MyCodingPreparations = ({ embedded = false }) => {
  const navigate = useNavigate();
  const [preparations, setPreparations] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadPreparations = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      await ensureAuthToken();
      const res = await fetch(`${API_URL}/job-coding-prep/preparations`, {
        headers: { ...getAuthHeaders() },
      });
      const data = await res.json();
      if (!res.ok) throw new Error(extractError(data, 'Could not load saved coding preparations'));
      setPreparations(Array.isArray(data.preparations) ? data.preparations : []);
    } catch (err) {
      setError(err.message === 'Failed to fetch' ? 'Cannot connect to backend. Make sure FastAPI is running.' : err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadPreparations();
  }, [loadPreparations]);

  const handleContinue = (prep) => {
    try {
      window.sessionStorage.setItem(
        'aiva_job_coding_prep_context',
        JSON.stringify({
          jobKey: prep.job_key,
          job: {
            job_id: prep.job_id,
            title: prep.job_title,
            company: prep.company,
            location: prep.location,
          },
          programmingLanguages: [],
        })
      );
    } catch {
      // Query parameter still identifies the saved preparation.
    }
    navigate(`/dashboard/job-coding-prep?jobKey=${encodeURIComponent(prep.job_key)}`);
  };

  const content = (
    <>
      {error && <ErrorBanner message={error} onDismiss={() => setError('')} />}

      {loading ? (
        <LoadingState message="Loading your coding preparations…" subMessage="Fetching saved job workspaces" />
      ) : preparations.length === 0 ? (
        <EmptyState
          icon={Code2}
          title="No saved coding preparations yet"
          description="Find a job in the Job Search Agent and click Prepare for this Job to start a persistent coding workspace."
          action={
            <button
              type="button"
              onClick={() => navigate('/dashboard/job-agent')}
              className="vex-btn-primary px-4 py-2 text-[13px] inline-flex items-center gap-2"
            >
              <Bot className="w-4 h-4" /> Go to Job Search
            </button>
          }
        />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {preparations.map((prep) => {
            const pct = prep.progress_percent ?? 0;
            const statusClass = STATUS_BADGE[prep.status] || STATUS_BADGE['Not Started'];
            return (
              <div key={prep.job_key} className="vex-card p-5 flex flex-col justify-between gap-4">
                <div className="space-y-3">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="text-[12px] text-white/50 flex items-center gap-1.5">
                        <Building2 className="w-3.5 h-3.5 flex-shrink-0" strokeWidth={1.5} />
                        <span className="truncate">{prep.company || 'Company'}</span>
                      </p>
                      <h3 className="text-[16px] font-medium text-white mt-1 truncate">
                        {prep.job_title}
                      </h3>
                      {prep.location && (
                        <p className="text-[12px] text-white/40 mt-1 flex items-center gap-1">
                          <MapPin className="w-3 h-3" strokeWidth={1.5} />
                          {prep.location}
                        </p>
                      )}
                    </div>
                    <span className={`px-2.5 py-1 rounded-lg text-[11px] font-medium flex-shrink-0 ${statusClass}`}>
                      {prep.status}
                    </span>
                  </div>

                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between text-[12px]">
                      <span className="text-white/50">
                        {prep.solved_count}/{prep.total_questions} questions solved
                      </span>
                      <span className="text-white/75 font-medium">{pct}%</span>
                    </div>
                    <div className="w-full h-2 rounded-full overflow-hidden" style={{ background: 'rgba(255,255,255,0.08)' }}>
                      <div
                        className={`h-full rounded-full transition-all duration-300 ${
                          prep.status === 'Completed' ? 'bg-emerald-400' : 'bg-white/80'
                        }`}
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-between pt-3" style={{ borderTop: '1px solid rgba(255,255,255,0.06)' }}>
                  <span className="text-[11px] text-white/35 flex items-center gap-1">
                    {prep.status === 'Completed' ? (
                      <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                    ) : (
                      <Clock className="w-3.5 h-3.5" />
                    )}
                    {prep.updated_at ? new Date(prep.updated_at).toLocaleDateString() : 'Saved'}
                  </span>
                  <button
                    type="button"
                    onClick={() => handleContinue(prep)}
                    className="vex-btn-primary px-4 py-2 text-[12px] inline-flex items-center gap-1.5"
                  >
                    Continue Preparation
                    <ArrowRight className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </>
  );

  if (embedded) {
    return (
      <section className="vex-card-solid p-5 md:p-6 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <span className="kicker">Job-Specific Practice</span>
            <h2 className="text-[16px] font-medium text-white mt-1">My Coding Preparations</h2>
            <p className="text-[12.5px] text-white/45 mt-0.5">
              Your saved job-specific coding practice workspaces.
            </p>
          </div>
          <button
            type="button"
            onClick={loadPreparations}
            disabled={loading}
            className="flex items-center gap-1.5 text-[12px] text-white/50 hover:text-white px-3 py-1.5 rounded-lg transition-colors self-start sm:self-center"
            style={{ background: 'rgba(255,255,255,0.04)' }}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} strokeWidth={1.5} />
            Refresh
          </button>
        </div>
        {content}
      </section>
    );
  }

  return (
    <div className="max-w-[1100px] mx-auto space-y-6">
      <PageHeader
        kicker="Coding Preparation"
        title="My Coding Preparations"
        subtitle="Your saved job-specific coding practice workspaces."
        actions={
          <button
            type="button"
            onClick={loadPreparations}
            disabled={loading}
            className="flex items-center gap-1.5 text-[12px] text-white/50 hover:text-white px-3 py-1.5 rounded-lg transition-colors"
            style={{ background: 'rgba(255,255,255,0.04)' }}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} strokeWidth={1.5} />
            Refresh
          </button>
        }
      />
      {content}
    </div>
  );
};

export default MyCodingPreparations;

import React, { useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import {
  ArrowLeft,
  Briefcase,
  CheckCircle2,
  Circle,
  Code2,
  ExternalLink,
  Filter,
  Loader2,
  Play,
  Sparkles,
} from 'lucide-react';
import { EmptyState, ErrorBanner, LoadingState } from '../ui';
import CodingProblemPanel from './CodingProblemPanel';
import CodingEditor from './CodingEditor';
import CodingConsole from './CodingConsole';
import {
  API_URL,
  LANGUAGE_OPTIONS,
  getDifficultyPillStyle,
  resolveProblemCode,
} from './codingApi';
import { ensureAuthToken, getAuthHeaders } from '../../lib/session';
import { extractError } from '../../lib/api';

const PREP_CONTEXT_KEY = 'aiva_job_coding_prep_context';

const readStoredPrepContext = () => {
  try {
    const raw = window.sessionStorage.getItem(PREP_CONTEXT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed?.job ? parsed : null;
  } catch {
    return null;
  }
};

const JobCodingPrep = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const queryJobKey = searchParams.get('jobKey') || '';

  const initialContext = useMemo(() => {
    if (location.state?.job) return location.state;
    return readStoredPrepContext();
  }, [location.state]);

  const job = initialContext?.job || null;
  const effectiveJobKey = queryJobKey || initialContext?.jobKey || '';
  const programmingLanguages = useMemo(
    () => (Array.isArray(initialContext?.programmingLanguages) ? initialContext.programmingLanguages : []),
    [initialContext]
  );

  const [loading, setLoading] = useState(Boolean(job || effectiveJobKey));
  const [error, setError] = useState('');
  const [prepData, setPrepData] = useState(null);
  const [filter, setFilter] = useState('All');
  const [expandedProblemId, setExpandedProblemId] = useState(null);

  // Active "Solve in AIVA" workspace state (completely isolated from CodingRound)
  const [activeProblemId, setActiveProblemId] = useState(null);
  const [languageByProblem, setLanguageByProblem] = useState({});
  const [drafts, setDrafts] = useState({});
  const [consoleTab, setConsoleTab] = useState('samples');
  const [sampleRunsByProblem, setSampleRunsByProblem] = useState({});
  const [sampleErrorsByProblem, setSampleErrorsByProblem] = useState({});
  const [customInputByProblem, setCustomInputByProblem] = useState({});
  const [customRunsByProblem, setCustomRunsByProblem] = useState({});
  const [customErrorsByProblem, setCustomErrorsByProblem] = useState({});
  const [submissionsByProblem, setSubmissionsByProblem] = useState({});
  const [submissionErrorsByProblem, setSubmissionErrorsByProblem] = useState({});
  const [isRunningSamples, setIsRunningSamples] = useState(false);
  const [isRunningCustom, setIsRunningCustom] = useState(false);
  const [isSubmittingQuestion, setIsSubmittingQuestion] = useState(false);

  useEffect(() => {
    if (!job && !effectiveJobKey) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    const loadRecommendations = async () => {
      setLoading(true);
      setError('');
      try {
        await ensureAuthToken();
        let data;
        if (queryJobKey && !location.state?.job) {
          const res = await fetch(`${API_URL}/job-coding-prep/preparations/${encodeURIComponent(queryJobKey)}`, {
            headers: { ...getAuthHeaders() },
          });
          data = await res.json();
          if (!res.ok) throw new Error(extractError(data, 'Could not load saved coding preparation'));
        } else if (job) {
          const requiredSkills = [
            ...(Array.isArray(job.matched_skills) ? job.matched_skills : []),
            ...(Array.isArray(job.missing_skills) ? job.missing_skills : []),
          ];
          const res = await fetch(`${API_URL}/job-coding-prep/recommend`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
            body: JSON.stringify({
              job_id: String(job.job_id || job.id || ''),
              title: String(job.title || ''),
              company: String(job.company || ''),
              location: String(job.location || ''),
              description: String(job.description || job.match_summary || ''),
              required_skills: requiredSkills,
              programming_languages: programmingLanguages,
            }),
          });
          data = await res.json();
          if (!res.ok) throw new Error(extractError(data, 'Could not load job coding preparation questions'));
        } else {
          const res = await fetch(`${API_URL}/job-coding-prep/preparations/${encodeURIComponent(effectiveJobKey)}`, {
            headers: { ...getAuthHeaders() },
          });
          data = await res.json();
          if (!res.ok) throw new Error(extractError(data, 'Could not load saved coding preparation'));
        }

        if (!cancelled && data) {
          setPrepData(data);
          if (data.job_key && data.job_key !== queryJobKey) {
            setSearchParams({ jobKey: data.job_key }, { replace: true });
          }
          try {
            window.sessionStorage.setItem(
              PREP_CONTEXT_KEY,
              JSON.stringify({
                jobKey: data.job_key,
                job: {
                  job_id: data.job_id,
                  title: data.job_title,
                  company: data.company,
                  location: data.location,
                },
                programmingLanguages,
              })
            );
          } catch {
            // Ignore storage errors.
          }
        }
      } catch (err) {
        if (!cancelled) setError(err.message);
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    loadRecommendations();
    return () => {
      cancelled = true;
    };
  }, [job, effectiveJobKey, queryJobKey, location.state, programmingLanguages, setSearchParams]);

  const questions = useMemo(() => prepData?.questions || [], [prepData]);

  const filteredQuestions = useMemo(() => {
    return questions.filter((q) => {
      if (filter === 'Easy' || filter === 'Medium' || filter === 'Hard') return q.difficulty === filter;
      if (filter === 'Solved') return Boolean(q.solved);
      if (filter === 'Unsolved') return !q.solved;
      return true;
    });
  }, [questions, filter]);

  const solvedCount = useMemo(() => questions.filter((q) => q.solved).length, [questions]);
  const progressPct = questions.length > 0 ? Math.round((solvedCount / questions.length) * 100) : 0;

  const activeProblem = useMemo(
    () => questions.find((q) => q.id === activeProblemId) || null,
    [questions, activeProblemId]
  );

  const currentLanguage = (activeProblemId && languageByProblem[activeProblemId]) || 'python';
  const currentCode = resolveProblemCode(activeProblem, drafts, currentLanguage);

  const handleCodeChange = (problemId, lang, val) => {
    setDrafts((prev) => ({
      ...prev,
      [problemId]: { ...(prev[problemId] || {}), [lang]: val },
    }));
  };

  const handleResetCode = () => {
    if (!activeProblem) return;
    const starter = activeProblem.starter_code?.[currentLanguage] || '';
    handleCodeChange(activeProblem.id, currentLanguage, starter);
  };

  const handleRunSamples = async () => {
    if (!activeProblem || isRunningSamples) return;
    setIsRunningSamples(true);
    setConsoleTab('samples');
    setSampleErrorsByProblem((prev) => ({ ...prev, [activeProblem.id]: null }));
    try {
      await ensureAuthToken();
      const res = await fetch(`${API_URL}/job-coding-prep/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify({
          problem_id: activeProblem.id,
          language: currentLanguage,
          source_code: currentCode,
          mode: 'samples',
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(extractError(data, 'Sample execution failed'));
      setSampleRunsByProblem((prev) => ({ ...prev, [activeProblem.id]: data }));
    } catch (err) {
      setSampleErrorsByProblem((prev) => ({
        ...prev,
        [activeProblem.id]: { message: err.message },
      }));
    } finally {
      setIsRunningSamples(false);
    }
  };

  const handleRunCustom = async () => {
    if (!activeProblem || isRunningCustom) return;
    setIsRunningCustom(true);
    setConsoleTab('custom');
    setCustomErrorsByProblem((prev) => ({ ...prev, [activeProblem.id]: null }));
    try {
      await ensureAuthToken();
      const res = await fetch(`${API_URL}/job-coding-prep/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify({
          problem_id: activeProblem.id,
          language: currentLanguage,
          source_code: currentCode,
          mode: 'custom',
          custom_input: customInputByProblem[activeProblem.id] || '',
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(extractError(data, 'Custom execution failed'));
      setCustomRunsByProblem((prev) => ({ ...prev, [activeProblem.id]: data }));
    } catch (err) {
      setCustomErrorsByProblem((prev) => ({
        ...prev,
        [activeProblem.id]: { message: err.message },
      }));
    } finally {
      setIsRunningCustom(false);
    }
  };

  const handleSubmitSolution = async () => {
    if (!activeProblem || !prepData?.job_key || isSubmittingQuestion) return;
    setIsSubmittingQuestion(true);
    setConsoleTab('submission');
    setSubmissionErrorsByProblem((prev) => ({ ...prev, [activeProblem.id]: null }));
    try {
      await ensureAuthToken();
      const res = await fetch(`${API_URL}/job-coding-prep/submit`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify({
          job_key: prepData.job_key,
          problem_id: activeProblem.id,
          language: currentLanguage,
          source_code: currentCode,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(extractError(data, 'Submission failed'));
      setSubmissionsByProblem((prev) => ({ ...prev, [activeProblem.id]: data }));

      // Mark solved ONLY when accepted
      if (data.solved && data.overall_verdict === 'accepted') {
        setPrepData((prev) => {
          if (!prev) return prev;
          const updatedQuestions = prev.questions.map((q) =>
            q.id === activeProblem.id ? { ...q, solved: true, solved_at: data.submitted_at } : q
          );
          return {
            ...prev,
            questions: updatedQuestions,
            solved_count: updatedQuestions.filter((q) => q.solved).length,
          };
        });
      }
    } catch (err) {
      setSubmissionErrorsByProblem((prev) => ({
        ...prev,
        [activeProblem.id]: { message: err.message },
      }));
    } finally {
      setIsSubmittingQuestion(false);
    }
  };

  if (!job && !effectiveJobKey) {
    return (
      <div className="max-w-[900px] mx-auto py-8">
        <EmptyState
          icon={Code2}
          title="No job selected for coding preparation"
          description="Select a job from the Job Search Agent or open a saved workspace from My Coding Preparations."
          action={
            <button
              type="button"
              onClick={() => navigate('/dashboard/coding')}
              className="vex-btn-primary px-4 py-2 text-[13px] inline-flex items-center gap-2"
            >
              <Briefcase className="w-4 h-4" /> Coding Round
            </button>
          }
        />
      </div>
    );
  }

  if (loading) {
    return <LoadingState message="Preparing job-specific coding practice…" subMessage="Selecting relevant DSA & role problems" />;
  }

  // Option A: Solve in AIVA — Reused Coding Round Split-Pane Workspace
  if (activeProblem) {
    return (
      <div className="max-w-[1460px] mx-auto space-y-4">
        <header
          className="rounded-2xl px-4 py-3 flex flex-wrap items-center justify-between gap-3"
          style={{ background: '#111114', border: '1px solid rgba(255, 255, 255, 0.09)' }}
        >
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setActiveProblemId(null)}
              className="vex-btn-secondary px-3 py-1.5 text-[12px] inline-flex items-center gap-1.5"
            >
              <ArrowLeft className="w-3.5 h-3.5" /> Back to Problems
            </button>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-[13px] font-medium text-white">{activeProblem.title}</span>
                {activeProblem.solved && (
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                    <CheckCircle2 className="w-3 h-3" /> Solved
                  </span>
                )}
              </div>
              <p className="text-[11px] text-white/45">
                {prepData?.company} · {prepData?.job_title}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <select
              aria-label="Programming language"
              value={currentLanguage}
              onChange={(e) =>
                setLanguageByProblem((prev) => ({ ...prev, [activeProblem.id]: e.target.value }))
              }
              className="vex-input py-1.5 px-3 text-[12px]"
            >
              {LANGUAGE_OPTIONS.map((opt) => (
                <option key={opt.id} value={opt.id} style={{ background: '#111114' }}>
                  {opt.label}
                </option>
              ))}
            </select>
            {activeProblem.leetcode_url && (
              <a
                href={activeProblem.leetcode_url}
                target="_blank"
                rel="noopener noreferrer"
                className="vex-btn-secondary px-3 py-1.5 text-[12px] inline-flex items-center gap-1.5"
              >
                <ExternalLink className="w-3.5 h-3.5" /> Solve on LeetCode
              </a>
            )}
          </div>
        </header>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-stretch">
          <section className="lg:col-span-5 vex-card-solid overflow-hidden lg:h-[calc(100vh-14.5rem)] lg:min-h-[600px] lg:overflow-y-auto">
            <CodingProblemPanel
              problem={activeProblem}
              questionSubmission={submissionsByProblem[activeProblem.id]}
            />
          </section>

          <section className="lg:col-span-7 vex-card-solid overflow-hidden flex flex-col min-h-[600px] lg:h-[calc(100vh-14.5rem)]">
            <CodingEditor
              code={currentCode}
              language={currentLanguage}
              starterCode={activeProblem.starter_code?.[currentLanguage] || ''}
              onChange={(val) => handleCodeChange(activeProblem.id, currentLanguage, val)}
              onRunSamples={handleRunSamples}
              onToggleCustomInput={() => setConsoleTab('custom')}
              onSubmitQuestion={handleSubmitSolution}
              onRequestReset={handleResetCode}
              isRunningSamples={isRunningSamples}
              isRunningCustom={isRunningCustom}
              isSubmittingQuestion={isSubmittingQuestion}
              readOnly={false}
              customConsoleActive={consoleTab === 'custom'}
            />

            <CodingConsole
              activeTab={consoleTab}
              onTabChange={setConsoleTab}
              sampleRun={sampleRunsByProblem[activeProblem.id]}
              sampleError={sampleErrorsByProblem[activeProblem.id]}
              customInput={customInputByProblem[activeProblem.id] || ''}
              onCustomInputChange={(val) =>
                setCustomInputByProblem((prev) => ({ ...prev, [activeProblem.id]: val }))
              }
              customRun={customRunsByProblem[activeProblem.id]}
              customError={customErrorsByProblem[activeProblem.id]}
              onRunCustom={handleRunCustom}
              questionSubmission={submissionsByProblem[activeProblem.id]}
              submissionError={submissionErrorsByProblem[activeProblem.id]}
              isRunningSamples={isRunningSamples}
              isRunningCustom={isRunningCustom}
              isSubmittingQuestion={isSubmittingQuestion}
              readOnly={false}
            />
          </section>
        </div>
      </div>
    );
  }

  return (
    <div className="max-w-[1100px] mx-auto space-y-6">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <button
          type="button"
          onClick={() => (window.history.length > 1 ? navigate(-1) : navigate('/dashboard/coding'))}
          className="vex-btn-secondary px-3 py-1.5 text-[12px] inline-flex items-center gap-1.5"
        >
          <ArrowLeft className="w-3.5 h-3.5" /> Back
        </button>
        <button
          type="button"
          onClick={() => navigate('/dashboard/coding')}
          className="vex-btn-secondary px-3 py-1.5 text-[12px] inline-flex items-center gap-1.5"
        >
          Coding Round &amp; Preparations
        </button>
      </div>

      {error && <ErrorBanner message={error} onDismiss={() => setError('')} />}

      {/* Job & Progress Header */}
      <div className="vex-card p-6 space-y-4">
        <div className="flex flex-col md:flex-row md:items-start justify-between gap-4">
          <div>
            <p className="kicker">Job-Specific Coding Preparation</p>
            <h2 className="text-[22px] font-semibold text-white tracking-tight mt-1">
              {prepData?.job_title || job.title}
            </h2>
            <p className="text-[13px] text-white/50 mt-0.5">{prepData?.company || job.company}</p>
            <p className="text-[12px] text-white/40 mt-2 flex items-center gap-1.5">
              <Sparkles className="w-3.5 h-3.5 text-white/50 flex-shrink-0" />
              {prepData?.disclaimer ||
                'Job-relevant practice questions curated from verified coding problems (not official company interview questions).'}
            </p>
          </div>

          <div className="rounded-xl px-4 py-3 min-w-[200px]" style={{ background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.08)' }}>
            <div className="flex items-center justify-between text-[12px]">
              <span className="text-white/50">Progress</span>
              <span className="text-white font-medium">{solvedCount} / {questions.length} solved</span>
            </div>
            <div className="w-full h-2 rounded-full mt-2 overflow-hidden" style={{ background: 'rgba(255,255,255,0.08)' }}>
              <div
                className="h-full rounded-full transition-all duration-300 bg-emerald-400"
                style={{ width: `${progressPct}%` }}
              />
            </div>
            <p className="text-[11px] text-white/40 mt-1.5 text-right">{progressPct}% complete</p>
          </div>
        </div>

        {prepData?.recommended_topics?.length > 0 && (
          <div>
            <span className="text-[11px] uppercase tracking-wider text-white/40">Recommended Topics</span>
            <div className="flex flex-wrap gap-1.5 mt-1.5">
              {prepData.recommended_topics.map((topic, i) => (
                <span key={i} className="skill-pill">{topic}</span>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Filters */}
      <div className="flex items-center gap-2 flex-wrap">
        <Filter className="w-4 h-4 text-white/35" strokeWidth={1.5} />
        {['All', 'Easy', 'Medium', 'Hard', 'Solved', 'Unsolved'].map((item) => (
          <button
            key={item}
            type="button"
            onClick={() => setFilter(item)}
            className="text-[12px] px-3 py-1.5 rounded-lg transition-all"
            style={{
              background: filter === item ? 'rgba(255,255,255,0.1)' : 'transparent',
              color: filter === item ? '#FFFFFF' : 'rgba(255,255,255,0.5)',
              border: `1px solid ${filter === item ? 'rgba(255,255,255,0.2)' : 'rgba(255,255,255,0.08)'}`,
            }}
          >
            {item}
          </button>
        ))}
      </div>

      {/* Questions List */}
      <div className="space-y-2.5">
        {filteredQuestions.map((problem, idx) => {
          const isExpanded = expandedProblemId === problem.id;
          return (
            <div key={problem.id} className="vex-card overflow-hidden">
              <button
                type="button"
                onClick={() => setExpandedProblemId(isExpanded ? null : problem.id)}
                className="w-full px-5 py-4 flex items-center justify-between gap-4 text-left hover:bg-white/[0.02] transition-colors"
              >
                <div className="flex items-center gap-3 min-w-0">
                  {problem.solved ? (
                    <CheckCircle2 className="w-4 h-4 text-emerald-400 flex-shrink-0" />
                  ) : (
                    <Circle className="w-4 h-4 text-white/25 flex-shrink-0" />
                  )}
                  <div className="min-w-0">
                    <p className="text-[14px] font-medium text-white truncate">
                      {idx + 1}. {problem.title}
                    </p>
                    <p className="text-[11px] text-white/40 mt-0.5">{problem.topic}</p>
                  </div>
                </div>

                <div className="flex items-center gap-2.5 flex-shrink-0">
                  <span
                    className="text-[11px] font-medium px-2.5 py-0.5 rounded-md"
                    style={getDifficultyPillStyle(problem.difficulty)}
                  >
                    {problem.difficulty}
                  </span>
                  <span
                    className={`text-[11px] px-2.5 py-0.5 rounded-md ${
                      problem.solved
                        ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                        : 'bg-white/[0.04] text-white/50 border border-white/10'
                    }`}
                  >
                    {problem.solved ? 'Solved' : 'Unsolved'}
                  </span>
                </div>
              </button>

              {isExpanded && (
                <div
                  className="px-5 py-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
                  style={{ borderTop: '1px solid rgba(255,255,255,0.06)', background: 'rgba(255,255,255,0.015)' }}
                >
                  <p className="text-[12.5px] text-white/60 leading-relaxed line-clamp-2">
                    {problem.statement}
                  </p>
                  <div className="flex items-center gap-2 flex-shrink-0">
                    <button
                      type="button"
                      onClick={() => setActiveProblemId(problem.id)}
                      className="vex-btn-primary px-3.5 py-2 text-[12px] inline-flex items-center gap-1.5"
                    >
                      <Play className="w-3.5 h-3.5" /> Solve in AIVA
                    </button>
                    {problem.leetcode_url && (
                      <a
                        href={problem.leetcode_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="vex-btn-secondary px-3.5 py-2 text-[12px] inline-flex items-center gap-1.5"
                      >
                        <ExternalLink className="w-3.5 h-3.5" /> Solve on LeetCode
                      </a>
                    )}
                  </div>
                </div>
              )}
            </div>
          );
        })}

        {filteredQuestions.length === 0 && (
          <EmptyState
            icon={Code2}
            title={`No ${filter.toLowerCase()} questions`}
            description="Try selecting a different difficulty or status filter."
          />
        )}
      </div>
    </div>
  );
};

export default JobCodingPrep;

import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  RefreshCw,
  Loader2,
  Lock,
  CheckCircle2,
  XCircle,
  Code2,
  ArrowLeft,
  ChevronDown,
  ChevronUp,
  RotateCcw,
} from 'lucide-react';
import { PageHeader, StatCard, ErrorBanner } from '../ui';
import {
  formatReadableDuration,
  formatTimestampUtc,
  formatVerdictLabel,
  getDifficultyPillStyle,
  LANGUAGE_META_BY_ID,
} from './codingApi';

const CodingResults = ({
  result,
  error,
  onDismissError,
  onRetryGrading,
  isRetryingGrading,
  onStartNew,
}) => {
  const navigate = useNavigate();
  const [expandedCodeIds, setExpandedCodeIds] = useState({});

  if (!result) return null;

  const isPending = result.grading_status === 'pending_execution';
  const summaries = Array.isArray(result.problem_summaries) ? result.problem_summaries : [];
  const toggleCode = (problemId) => {
    setExpandedCodeIds((prev) => ({ ...prev, [problemId]: !prev[problemId] }));
  };

  return (
    <div className="max-w-[1080px] mx-auto space-y-6 animate-page-enter">
      <PageHeader
        kicker={result.auto_submitted ? 'Auto-Submitted Assessment' : 'Completed Assessment'}
        title={isPending ? 'Grading Pending Verification' : 'Coding Assessment Results'}
        subtitle={
          isPending
            ? 'Your code drafts and timestamps are permanently locked. Deterministic evaluation can be retried below.'
            : `Attempt ${result.attempt_id} deterministically graded across visible and hidden test cases.`
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => navigate('/dashboard')}
              className="vex-btn-secondary py-2 px-3.5 text-[12.5px] inline-flex items-center gap-1.5"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Dashboard
            </button>
            <button
              type="button"
              onClick={onStartNew}
              className="vex-btn-primary py-2 px-4 text-[12.5px] inline-flex items-center gap-1.5"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              Start New Assessment
            </button>
          </div>
        }
      />

      {error && (
        <ErrorBanner
          title="Grading Retry Notice"
          message={error}
          onDismiss={onDismissError}
          onRetry={isPending ? onRetryGrading : undefined}
        />
      )}

      {/* Pending Grading Banner */}
      {isPending && (
        <section
          role="status"
          className="vex-card-solid p-5 flex flex-col md:flex-row md:items-center md:justify-between gap-4"
          style={{ borderColor: 'rgba(255, 255, 255, 0.22)' }}
        >
          <div className="space-y-1.5">
            <div className="flex items-center gap-2">
              <Lock className="w-4 h-4 text-white" strokeWidth={1.8} />
              <h2 className="text-[15px] font-medium text-white">
                Execution Service Temporarily Unavailable
              </h2>
            </div>
            <p className="text-[13px] text-white/65 leading-relaxed">
              {result.grading_note ||
                'Assessment locked and submitted code preserved, but sandbox grading did not finish.'}
            </p>
            {result.grading_error && (
              <p className="text-[12px] font-mono text-white/45">{result.grading_error}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onRetryGrading}
            disabled={isRetryingGrading}
            className="vex-btn-primary py-2.5 px-5 text-[13px] inline-flex items-center gap-2 flex-shrink-0"
          >
            {isRetryingGrading ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                Retrying Grading…
              </>
            ) : (
              <>
                <RefreshCw className="w-4 h-4" />
                Retry Grading
              </>
            )}
          </button>
        </section>
      )}

      {/* Score & Status Summary Cards */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3.5">
        <StatCard
          label="Total Score"
          value={isPending || result.score == null ? 'Pending' : `${result.score} / ${result.total_points}`}
          sublabel={isPending ? 'Awaiting retry' : 'Deterministic score'}
        />
        <StatCard label="Solved" value={result.solved_count ?? 0} sublabel="All cases passed" />
        <StatCard
          label="Partial"
          value={result.partially_solved_count ?? 0}
          sublabel="Weighted credit"
        />
        <StatCard label="Attempted" value={result.attempted_count ?? 0} sublabel="0 cases passed" />
        <StatCard label="Unattempted" value={result.unattempted_count ?? 0} sublabel="No code submitted" />
        <StatCard
          label="Time Taken"
          value={formatReadableDuration(result.time_taken_seconds)}
          sublabel={result.timed_out ? 'Timer expired' : 'Completed'}
        />
      </div>

      {/* Submission Metadata Strip */}
      <div
        className="rounded-xl px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-[12px] text-white/50"
        style={{
          background: 'rgba(255, 255, 255, 0.025)',
          border: '1px solid rgba(255, 255, 255, 0.07)',
        }}
      >
        <span>Submitted: {formatTimestampUtc(result.submitted_at)}</span>
        <span className="font-mono">
          Status: {result.status} · Grading: {result.grading_status}
        </span>
      </div>

      {/* Per-Problem Summary Cards */}
      <section className="space-y-3">
        <h2 className="kicker">Problem Breakdown</h2>
        {summaries.map((item, idx) => {
          const langLabel =
            LANGUAGE_META_BY_ID[item.selected_language]?.label || item.selected_language || '—';
          const frozenCode = result.drafts?.[item.problem_id]?.[item.selected_language];
          const isCodeOpen = Boolean(expandedCodeIds[item.problem_id]);

          return (
            <div key={item.problem_id} className="vex-card-solid p-5 space-y-4">
              <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[12px] font-mono text-white/40">Q{idx + 1}</span>
                    <h3 className="text-[16px] font-medium text-white">{item.title}</h3>
                    <span
                      className="text-[11px] font-medium px-2 py-0.5 rounded-md"
                      style={getDifficultyPillStyle(item.difficulty)}
                    >
                      {item.difficulty}
                    </span>
                    <span className="skill-pill text-[11px]">{item.topic}</span>
                  </div>
                  <div className="flex flex-wrap items-center gap-3 text-[12px] text-white/50 font-mono">
                    <span>Language: {langLabel}</span>
                    <span>Verdict: {formatVerdictLabel(item.evaluation_status)}</span>
                    {item.passed_test_cases != null && (
                      <span>
                        Cases: {item.passed_test_cases}/{item.total_test_cases} (Visible{' '}
                        {item.visible_passed}/{item.visible_total} · Hidden {item.hidden_passed}/
                        {item.hidden_total})
                      </span>
                    )}
                    {item.max_time_ms != null && <span>Max Time: {item.max_time_ms} ms</span>}
                    {item.max_memory_kb != null && <span>Max Memory: {item.max_memory_kb} KB</span>}
                  </div>
                </div>

                <div className="flex items-center gap-3 flex-shrink-0">
                  <div className="text-right">
                    <p className="text-[18px] font-mono font-medium text-white">
                      {item.score == null ? 'Pending' : `${item.score} / ${item.points}`}
                    </p>
                    <p className="text-[11px] text-white/40">points</p>
                  </div>
                  {typeof frozenCode === 'string' && frozenCode.trim().length > 0 && (
                    <button
                      type="button"
                      onClick={() => toggleCode(item.problem_id)}
                      className="vex-btn-secondary py-1.5 px-3 text-[12px] inline-flex items-center gap-1.5"
                    >
                      <Code2 className="w-3.5 h-3.5" />
                      {isCodeOpen ? 'Hide Code' : 'View Submitted Code'}
                      {isCodeOpen ? (
                        <ChevronUp className="w-3.5 h-3.5" />
                      ) : (
                        <ChevronDown className="w-3.5 h-3.5" />
                      )}
                    </button>
                  )}
                </div>
              </div>

              {/* Sanitized Test Case Pills */}
              {Array.isArray(item.test_case_results) && item.test_case_results.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  {item.test_case_results.map((tc) => (
                    <span
                      key={tc.case_index}
                      className="inline-flex items-center gap-1.5 text-[11px] font-mono px-2.5 py-1 rounded-md"
                      style={{
                        background: tc.passed
                          ? 'rgba(255, 255, 255, 0.08)'
                          : 'rgba(255, 255, 255, 0.03)',
                        color: tc.passed ? '#FFFFFF' : 'rgba(255, 255, 255, 0.55)',
                        border: '1px solid rgba(255, 255, 255, 0.08)',
                      }}
                    >
                      {tc.is_hidden ? (
                        <Lock className="w-3 h-3 opacity-60" />
                      ) : tc.passed ? (
                        <CheckCircle2 className="w-3 h-3" />
                      ) : (
                        <XCircle className="w-3 h-3 opacity-60" />
                      )}
                      {tc.is_hidden ? `Hidden #${tc.case_index}` : `Sample #${tc.case_index}`} ·{' '}
                      {tc.status_label}
                    </span>
                  ))}
                </div>
              )}

              {/* Read-Only Frozen Submitted Code */}
              {isCodeOpen && typeof frozenCode === 'string' && (
                <div className="space-y-1.5 pt-2 border-t" style={{ borderColor: 'rgba(255,255,255,0.06)' }}>
                  <div className="flex items-center justify-between text-[11px] text-white/45">
                    <span>Frozen Submitted Draft ({langLabel}) — Read-Only</span>
                    <Lock className="w-3 h-3" />
                  </div>
                  <pre
                    className="text-[12px] font-mono text-white/85 p-3.5 rounded-xl overflow-x-auto max-h-72 m-0 leading-relaxed"
                    style={{
                      background: '#08080a',
                      border: '1px solid rgba(255, 255, 255, 0.08)',
                    }}
                  >
                    {frozenCode}
                  </pre>
                </div>
              )}
            </div>
          );
        })}
      </section>
    </div>
  );
};

export default CodingResults;

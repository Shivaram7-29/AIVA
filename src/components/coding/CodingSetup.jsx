import React from 'react';
import { Code2, Play, ShieldCheck, Timer, Loader2, ArrowRight, Terminal } from 'lucide-react';
import { PageHeader, StatCard, ErrorBanner } from '../ui';
import { LANGUAGE_OPTIONS, getDifficultyPillStyle } from './codingApi';
import MyCodingPreparations from './MyCodingPreparations';

const DIFFICULTY_BREAKDOWN = [
  { level: 'Easy', points: 20, count: 1, detail: 'Core fundamentals, arrays, strings, or hashing.' },
  { level: 'Medium', points: 30, count: 1, detail: 'Two pointers, sliding windows, stacks, or trees.' },
  { level: 'Hard', points: 50, count: 1, detail: 'Dynamic programming or multi-constraint optimization.' },
];

const INSTRUCTIONS = [
  'The 90-minute server-authoritative countdown begins when you click Start Assessment.',
  'Each problem maintains independent drafts per language that auto-save while you code and persist across browser reloads.',
  'Use Run Samples for visible sample verification or Custom Input to test arbitrary standard input before submitting.',
  'Submit Solution grades your code against visible and hidden test cases without revealing hidden test inputs.',
  'When the timer expires or you finish the assessment, all drafts lock permanently for deterministic evaluation.',
];

const CodingSetup = ({
  onStart,
  isStarting,
  error,
  onDismissError,
  onResumeAttempt,
  resumableAttemptId,
}) => {
  return (
    <div className="max-w-[1040px] mx-auto space-y-6 animate-page-enter">
      <PageHeader
        kicker="Technical Assessment"
        title="Coding Round"
        subtitle="Solve three curated algorithmic problems in a sandboxed environment with real-time sample verification and deterministic hidden-test scoring."
      />

      {error && (
        <ErrorBanner
          title="Could not start coding assessment"
          message={error}
          onDismiss={onDismissError}
          onRetry={
            resumableAttemptId
              ? () => onResumeAttempt(resumableAttemptId)
              : undefined
          }
        />
      )}

      {/* Key Metrics */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard label="Problems" value="3" sublabel="Balanced Easy · Medium · Hard" />
        <StatCard label="Total Points" value="100" sublabel="20 + 30 + 50 weighted" />
        <StatCard label="Duration" value="90m" sublabel="Server-enforced timer" />
        <StatCard label="Languages" value="4" sublabel="Python · Java · C++17 · JS" />
      </div>

      {/* Breakdown & Supported Languages */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <section className="lg:col-span-7 vex-card-solid p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <span className="kicker">Scoring Rubric</span>
              <h2 className="text-[16px] font-medium text-white mt-1">Assessment Blueprint</h2>
            </div>
            <span className="text-[12px] font-mono text-white/50">100 pts max</span>
          </div>

          <div className="space-y-2.5">
            {DIFFICULTY_BREAKDOWN.map((item) => (
              <div
                key={item.level}
                className="rounded-xl p-3.5 flex items-center justify-between gap-4"
                style={{
                  background: 'rgba(255, 255, 255, 0.03)',
                  border: '1px solid rgba(255, 255, 255, 0.07)',
                }}
              >
                <div className="space-y-1 min-w-0">
                  <div className="flex items-center gap-2.5">
                    <span
                      className="text-[11px] font-medium px-2.5 py-0.5 rounded-md"
                      style={getDifficultyPillStyle(item.level)}
                    >
                      {item.level}
                    </span>
                    <span className="text-[13px] font-medium text-white">
                      {item.count} Question
                    </span>
                  </div>
                  <p className="text-[12px] text-white/45 leading-relaxed">{item.detail}</p>
                </div>
                <div className="text-right flex-shrink-0">
                  <p className="text-[18px] font-mono font-medium text-white">{item.points}</p>
                  <p className="text-[11px] text-white/40">points</p>
                </div>
              </div>
            ))}
          </div>
        </section>

        <section className="lg:col-span-5 vex-card-solid p-5 space-y-4">
          <div>
            <span className="kicker">Execution Sandboxes</span>
            <h2 className="text-[16px] font-medium text-white mt-1">Supported Runtimes</h2>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-1 gap-2.5">
            {LANGUAGE_OPTIONS.map((lang) => (
              <div
                key={lang.id}
                className="rounded-xl px-3.5 py-3 flex items-center justify-between"
                style={{
                  background: 'rgba(255, 255, 255, 0.03)',
                  border: '1px solid rgba(255, 255, 255, 0.07)',
                }}
              >
                <div className="flex items-center gap-2.5">
                  <Code2 className="w-4 h-4 text-white/60" strokeWidth={1.6} />
                  <span className="text-[13px] font-medium text-white">{lang.label}</span>
                </div>
                <span className="text-[11px] font-mono text-white/45">{lang.runtimeLabel}</span>
              </div>
            ))}
          </div>

          <div
            className="rounded-xl p-3 flex items-center gap-2.5 text-[12px] text-white/50"
            style={{
              background: 'rgba(255, 255, 255, 0.025)',
              border: '1px solid rgba(255, 255, 255, 0.06)',
            }}
          >
            <Terminal className="w-4 h-4 text-white/45 flex-shrink-0" strokeWidth={1.6} />
            <span>Standard input (stdin) / standard output (stdout) execution via Judge0 CE.</span>
          </div>
        </section>
      </div>

      {/* Instructions & Start CTA */}
      <section className="vex-card-solid p-5 md:p-6 space-y-5">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
          <div>
            <span className="kicker">Instructions</span>
            <h2 className="text-[16px] font-medium text-white mt-1">Before you begin</h2>
          </div>
          <div className="flex items-center gap-4 text-[12px] text-white/45">
            <span className="inline-flex items-center gap-1.5">
              <Timer className="w-3.5 h-3.5" strokeWidth={1.6} /> 90 Minutes
            </span>
            <span className="inline-flex items-center gap-1.5">
              <ShieldCheck className="w-3.5 h-3.5" strokeWidth={1.6} /> Hidden Test Grading
            </span>
          </div>
        </div>

        <ul className="space-y-2.5">
          {INSTRUCTIONS.map((text, idx) => (
            <li key={idx} className="flex items-start gap-3 text-[13px] text-white/65 leading-relaxed">
              <span
                className="w-5 h-5 rounded-md flex items-center justify-center text-[11px] font-mono text-white/60 flex-shrink-0 mt-0.5"
                style={{
                  background: 'rgba(255, 255, 255, 0.05)',
                  border: '1px solid rgba(255, 255, 255, 0.08)',
                }}
              >
                {idx + 1}
              </span>
              <span>{text}</span>
            </li>
          ))}
        </ul>

        <div
          className="pt-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 border-t"
          style={{ borderColor: 'rgba(255, 255, 255, 0.08)' }}
        >
          <p className="text-[12px] text-white/40">
            Starting creates a timed session bound to your browser session ID.
          </p>
          <div className="flex items-center gap-3">
            {resumableAttemptId && (
              <button
                type="button"
                onClick={() => onResumeAttempt(resumableAttemptId)}
                disabled={isStarting}
                className="vex-btn-secondary py-2.5 px-4 text-[13px] inline-flex items-center gap-2"
              >
                Resume Existing
                <ArrowRight className="w-3.5 h-3.5" />
              </button>
            )}
            <button
              type="button"
              onClick={onStart}
              disabled={isStarting}
              className="vex-btn-primary py-3 px-6 text-[14px] inline-flex items-center justify-center gap-2"
            >
              {isStarting ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  Initializing Workspace…
                </>
              ) : (
                <>
                  <Play className="w-4 h-4" fill="currentColor" strokeWidth={1.5} />
                  Start Assessment
                </>
              )}
            </button>
          </div>
        </div>
      </section>

      {/* Job-Specific Coding Preparations */}
      <MyCodingPreparations embedded />
    </div>
  );
};

export default CodingSetup;

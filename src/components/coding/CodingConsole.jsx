import React, { useRef } from 'react';
import { AlertCircle, CheckCircle2, XCircle, Lock, Loader2, Play, Clock, HardDrive } from 'lucide-react';
import {
  CODING_CUSTOM_STDIN_MAX_BYTES,
  formatVerdictLabel,
  utf8ByteLength,
} from './codingApi';

const MetricsStrip = ({ timeMs, memoryKb }) => (
  <div className="flex items-center gap-3 text-[11px] font-mono text-white/45">
    {timeMs != null && (
      <span className="inline-flex items-center gap-1">
        <Clock className="w-3 h-3" /> {timeMs} ms
      </span>
    )}
    {memoryKb != null && (
      <span className="inline-flex items-center gap-1">
        <HardDrive className="w-3 h-3" /> {memoryKb} KB
      </span>
    )}
  </div>
);

const OutputBlock = ({ label, text, subtle = false }) => {
  if (!text) return null;
  return (
    <div className="space-y-1">
      <p className="text-[11px] uppercase tracking-wider text-white/40">{label}</p>
      <pre
        className="text-[12px] font-mono p-2.5 rounded-lg overflow-x-auto max-h-36 whitespace-pre-wrap break-words m-0"
        style={{
          background: '#070709',
          color: subtle ? 'rgba(255, 255, 255, 0.7)' : 'rgba(255, 255, 255, 0.9)',
          border: '1px solid rgba(255, 255, 255, 0.07)',
        }}
      >
        {text}
      </pre>
    </div>
  );
};

const ExecutionErrorBox = ({ title, error, testId }) => {
  if (!error?.message) return null;
  return (
    <div
      role="status"
      aria-live="polite"
      data-testid={testId}
      className="rounded-xl p-3 flex items-start gap-2.5 text-[12.5px]"
      style={{
        background: 'rgba(255, 255, 255, 0.045)',
        border: '1px solid rgba(255, 255, 255, 0.16)',
      }}
    >
      <AlertCircle className="w-4 h-4 text-white/75 flex-shrink-0 mt-0.5" strokeWidth={1.75} />
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-white">{title}</span>
          {error.status > 0 && (
            <span
              className="text-[10.5px] font-mono px-1.5 py-0.5 rounded-md text-white/75"
              style={{ background: 'rgba(255, 255, 255, 0.09)' }}
            >
              HTTP {error.status}
            </span>
          )}
        </div>
        <p className="text-[12px] text-white/70 leading-relaxed whitespace-pre-wrap break-words m-0">
          {error.message}
        </p>
      </div>
    </div>
  );
};

const CodingConsole = ({
  activeTab,
  onTabChange,
  sampleRun,
  sampleError,
  customInput,
  onCustomInputChange,
  customRun,
  customError,
  onRunCustom,
  questionSubmission,
  submissionError,
  isRunningSamples,
  isRunningCustom,
  isSubmittingQuestion,
  readOnly = false,
}) => {
  const customBytes = utf8ByteLength(customInput);
  const customTooLarge = customBytes > CODING_CUSTOM_STDIN_MAX_BYTES;
  const isBusy = Boolean(isRunningSamples || isRunningCustom || isSubmittingQuestion);
  const tabRefs = useRef({});

  const tabs = [
    { id: 'samples', label: 'Sample Results' },
    { id: 'custom', label: 'Custom Input' },
    { id: 'submission', label: 'Submission Verdict' },
  ];

  const handleTabKeyDown = (event, idx) => {
    let targetIdx = null;
    if (event.key === 'ArrowRight') targetIdx = (idx + 1) % tabs.length;
    else if (event.key === 'ArrowLeft') targetIdx = (idx - 1 + tabs.length) % tabs.length;
    else if (event.key === 'Home') targetIdx = 0;
    else if (event.key === 'End') targetIdx = tabs.length - 1;
    if (targetIdx === null) return;
    event.preventDefault();
    const nextTab = tabs[targetIdx];
    onTabChange(nextTab.id);
    tabRefs.current[nextTab.id]?.focus();
  };

  return (
    <div className="flex flex-col h-[260px] lg:h-[290px]" style={{ background: '#0b0b0e' }}>
      {/* Console Tab Header */}
      <div
        className="px-4 flex items-center justify-between border-b flex-shrink-0"
        style={{ borderColor: 'rgba(255, 255, 255, 0.07)' }}
      >
        <div
          role="tablist"
          aria-label="Execution output tabs"
          className="flex items-center gap-1 overflow-x-auto"
        >
          {tabs.map((tab, idx) => {
            const selected = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                ref={(el) => {
                  tabRefs.current[tab.id] = el;
                }}
                id={`coding-console-tab-${tab.id}`}
                type="button"
                role="tab"
                aria-selected={selected}
                aria-controls={`coding-console-panel-${tab.id}`}
                tabIndex={selected ? 0 : -1}
                onClick={() => onTabChange(tab.id)}
                onKeyDown={(event) => handleTabKeyDown(event, idx)}
                className={`px-3 py-2.5 text-[12px] font-medium border-b-2 transition-colors whitespace-nowrap ${
                  selected
                    ? 'text-white border-white'
                    : 'text-white/45 border-transparent hover:text-white/75'
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>

        {isBusy && (
          <div className="flex items-center gap-1.5 text-[11px] text-white/55 pr-1">
            <Loader2 className="w-3 h-3 animate-spin" />
            <span>Executing in sandbox…</span>
          </div>
        )}
      </div>

      {/* Tab Body */}
      <div
        id={`coding-console-panel-${activeTab}`}
        role="tabpanel"
        aria-labelledby={`coding-console-tab-${activeTab}`}
        tabIndex={0}
        className="flex-1 overflow-y-auto p-4 text-[12.5px] focus:outline-none"
      >
        {activeTab === 'samples' && (
          <div className="space-y-3">
            <ExecutionErrorBox
              title="Sample Execution Error"
              error={sampleError}
              testId="sample-execution-error"
            />
            {!sampleRun ? (
              !sampleError && (
                <p className="text-white/40 py-6 text-center">
                  Click <span className="text-white/75 font-medium">Run Samples</span> (or press
                  Ctrl+Enter) to verify your solution against visible sample cases.
                </p>
              )
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5">
                    {sampleRun.all_passed ? (
                      <CheckCircle2 className="w-4 h-4 text-white" strokeWidth={2} />
                    ) : (
                      <XCircle className="w-4 h-4 text-white/65" strokeWidth={2} />
                    )}
                    <span className="text-[13px] font-medium text-white">
                      {formatVerdictLabel(sampleRun.overall_verdict)}
                    </span>
                    <span className="text-[12px] font-mono text-white/55">
                      {sampleRun.passed_count}/{sampleRun.total_count} passed
                    </span>
                  </div>
                  <MetricsStrip timeMs={sampleRun.max_time_ms} memoryKb={sampleRun.max_memory_kb} />
                </div>

                <OutputBlock label="Compilation Error" text={sampleRun.compile_error} />

                <div className="space-y-2">
                  {(sampleRun.results || []).map((tc) => (
                    <div
                      key={tc.case_index}
                      className="rounded-xl p-3 space-y-2.5"
                      style={{
                        background: 'rgba(255, 255, 255, 0.025)',
                        border: '1px solid rgba(255, 255, 255, 0.07)',
                      }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="text-[12px] font-medium text-white/80">
                            Sample #{tc.case_index}
                          </span>
                          <span
                            className="text-[11px] px-2 py-0.5 rounded-md font-medium"
                            style={{
                              background: tc.passed
                                ? 'rgba(255, 255, 255, 0.12)'
                                : 'rgba(255, 255, 255, 0.05)',
                              color: tc.passed ? '#FFFFFF' : 'rgba(255, 255, 255, 0.65)',
                            }}
                          >
                            {tc.status_label || formatVerdictLabel(tc.verdict)}
                          </span>
                        </div>
                        <MetricsStrip timeMs={tc.time_ms} memoryKb={tc.memory_kb} />
                      </div>

                      {!tc.is_hidden && (
                        <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                          <OutputBlock label="Input" text={tc.input} subtle />
                          <OutputBlock label="Expected" text={tc.expected_output} subtle />
                          <OutputBlock label="Actual Output" text={tc.actual_output || '(empty)'} />
                        </div>
                      )}
                      {!tc.is_hidden && <OutputBlock label="Stderr" text={tc.stderr} />}
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        )}

        {activeTab === 'custom' && (
          <div className="space-y-3">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
              <div className="flex items-center gap-2">
                <label htmlFor="custom-stdin-input" className="text-[12px] font-medium text-white/75">
                  Standard Input (stdin)
                </label>
                <span className="text-[11px] font-mono text-white/35">
                  {customBytes.toLocaleString()} / {CODING_CUSTOM_STDIN_MAX_BYTES.toLocaleString()} B
                </span>
              </div>
              <button
                type="button"
                onClick={onRunCustom}
                disabled={readOnly || isBusy || customTooLarge}
                className="vex-btn-primary py-1.5 px-3.5 text-[12px] inline-flex items-center gap-1.5 self-start sm:self-auto"
              >
                {isRunningCustom ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Play className="w-3.5 h-3.5" fill="currentColor" strokeWidth={1.5} />
                )}
                Execute Custom Input
              </button>
            </div>

            <textarea
              id="custom-stdin-input"
              value={customInput}
              onChange={(event) => onCustomInputChange(event.target.value)}
              disabled={readOnly}
              rows={3}
              placeholder="Enter custom stdin lines passed to your program..."
              className="vex-input font-mono text-[12.5px] resize-y min-h-[72px]"
            />

            {customTooLarge && (
              <p className="text-[12px] text-white/70">
                Custom input exceeds the maximum allowed size of 262,144 bytes.
              </p>
            )}

            <ExecutionErrorBox
              title="Custom Execution Error"
              error={customError}
              testId="custom-execution-error"
            />

            {customRun && (
              <div
                className="rounded-xl p-3 space-y-2.5"
                style={{
                  background: 'rgba(255, 255, 255, 0.025)',
                  border: '1px solid rgba(255, 255, 255, 0.07)',
                }}
              >
                <div className="flex items-center justify-between">
                  <span className="text-[12.5px] font-medium text-white">
                    {customRun.status_label || formatVerdictLabel(customRun.verdict)}
                  </span>
                  <MetricsStrip timeMs={customRun.time_ms} memoryKb={customRun.memory_kb} />
                </div>
                <OutputBlock label="Compilation Output" text={customRun.compile_output} />
                <OutputBlock label="Standard Output" text={customRun.stdout || '(no output)'} />
                <OutputBlock label="Standard Error" text={customRun.stderr} />
              </div>
            )}
          </div>
        )}

        {activeTab === 'submission' && (
          <div className="space-y-3">
            <ExecutionErrorBox
              title="Submission Execution Error"
              error={submissionError}
              testId="submission-execution-error"
            />
            {!questionSubmission ? (
              !submissionError && (
                <p className="text-white/40 py-6 text-center">
                  Submit your solution for this problem to run all visible and hidden test cases.
                </p>
              )
            ) : (
              <>
                <div
                  className="rounded-xl p-3.5 flex flex-wrap items-center justify-between gap-3"
                  style={{
                    background: 'rgba(255, 255, 255, 0.03)',
                    border: '1px solid rgba(255, 255, 255, 0.08)',
                  }}
                >
                  <div className="space-y-1">
                    <div className="flex items-center gap-2">
                      <span className="text-[13.5px] font-medium text-white">
                        {formatVerdictLabel(questionSubmission.evaluation_status)}
                      </span>
                      <span
                        className="text-[11px] font-mono px-2 py-0.5 rounded-md text-white/80"
                        style={{ background: 'rgba(255, 255, 255, 0.08)' }}
                      >
                        {questionSubmission.score} / {questionSubmission.max_points} pts
                      </span>
                    </div>
                    <p className="text-[11.5px] text-white/50 font-mono">
                      Visible {questionSubmission.visible_passed}/{questionSubmission.visible_total} ·
                      Hidden {questionSubmission.hidden_passed}/{questionSubmission.hidden_total} ·
                      Total {questionSubmission.passed_test_cases}/{questionSubmission.total_test_cases}
                    </p>
                  </div>
                  <MetricsStrip
                    timeMs={questionSubmission.max_time_ms}
                    memoryKb={questionSubmission.max_memory_kb}
                  />
                </div>

                <OutputBlock label="Compilation Error" text={questionSubmission.compile_error} />

                <div className="space-y-2">
                  {(questionSubmission.test_case_results || []).map((tc) => (
                    <div
                      key={tc.case_index}
                      className="rounded-xl p-3 space-y-2"
                      style={{
                        background: 'rgba(255, 255, 255, 0.025)',
                        border: '1px solid rgba(255, 255, 255, 0.06)',
                      }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          {tc.is_hidden ? (
                            <Lock className="w-3.5 h-3.5 text-white/45" />
                          ) : tc.passed ? (
                            <CheckCircle2 className="w-3.5 h-3.5 text-white" />
                          ) : (
                            <XCircle className="w-3.5 h-3.5 text-white/60" />
                          )}
                          <span className="text-[12px] font-medium text-white/80">
                            {tc.is_hidden
                              ? `Hidden Test #${tc.case_index}`
                              : `Sample Test #${tc.case_index}`}
                          </span>
                          <span
                            className="text-[11px] px-2 py-0.5 rounded-md"
                            style={{
                              background: tc.passed
                                ? 'rgba(255, 255, 255, 0.12)'
                                : 'rgba(255, 255, 255, 0.05)',
                              color: tc.passed ? '#FFFFFF' : 'rgba(255, 255, 255, 0.6)',
                            }}
                          >
                            {tc.status_label || formatVerdictLabel(tc.verdict)}
                          </span>
                        </div>
                        <MetricsStrip timeMs={tc.time_ms} memoryKb={tc.memory_kb} />
                      </div>

                      {!tc.is_hidden && (
                        <>
                          <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                            <OutputBlock label="Input" text={tc.input} subtle />
                            <OutputBlock label="Expected" text={tc.expected_output} subtle />
                            <OutputBlock label="Actual Output" text={tc.actual_output || '(empty)'} />
                          </div>
                          <OutputBlock label="Stderr" text={tc.stderr} />
                        </>
                      )}
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
};

export default CodingConsole;

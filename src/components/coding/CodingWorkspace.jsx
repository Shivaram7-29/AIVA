import React, { useRef } from 'react';
import { Clock, Code2, Check, Loader2, AlertCircle, Sparkles } from 'lucide-react';
import { ErrorBanner } from '../ui';
import CodingProblemPanel from './CodingProblemPanel';
import CodingHintPanel from './CodingHintPanel';
import CodingEditor from './CodingEditor';
import CodingConsole from './CodingConsole';
import {
  LANGUAGE_OPTIONS,
  formatTimer,
  hasModifiedDraft,
  resolveProblemCode,
} from './codingApi';

const CodingWorkspace = ({
  problems,
  currentIndex,
  onSelectProblem,
  selectedLanguageByProblem,
  defaultLanguage,
  onChangeLanguage,
  drafts,
  onCodeChange,
  questionSubmissions,
  timeLeft,
  saveState,
  error,
  onRetryError,
  onDismissError,
  consoleTab,
  onConsoleTabChange,
  sampleRunsByProblem,
  sampleErrorsByProblem,
  customInput,
  onCustomInputChange,
  customRunResult,
  customError,
  submissionError,
  onRunSamples,
  onRunCustom,
  onSubmitQuestion,
  onRequestReset,
  onRequestFinish,
  isRunningSamples,
  isRunningCustom,
  isSubmittingQuestion,
  isSubmittingAssessment,
  hintsByProblem,
  hintsRemaining,
  hintsLimit,
  hintsOpen,
  onToggleHintsOpen,
  onRequestHint,
  isRequestingHint,
  hintErrorByProblem,
  onDismissHintError,
  isLocked,
}) => {
  const currentProblem = problems[currentIndex] || problems[0];
  const currentProblemId = currentProblem?.id;
  const currentLanguage =
    (currentProblemId && selectedLanguageByProblem?.[currentProblemId]) ||
    defaultLanguage ||
    'python';
  const currentCode = resolveProblemCode(currentProblem, drafts, currentLanguage);
  const starterCode = currentProblem?.starter_code?.[currentLanguage] || '';
  const currentSubmission = currentProblemId ? questionSubmissions?.[currentProblemId] : null;
  const currentSampleRun = currentProblemId ? sampleRunsByProblem?.[currentProblemId] : null;
  const currentSampleError = currentProblemId ? sampleErrorsByProblem?.[currentProblemId] : null;
  const currentHints = (currentProblemId && hintsByProblem?.[currentProblemId]) || {};
  const currentHintError = currentProblemId ? hintErrorByProblem?.[currentProblemId] : '';
  const highestHintUnlocked = [1, 2, 3].reduce(
    (maxLv, lv) => (currentHints[String(lv)] ? lv : maxLv),
    0,
  );
  const nextHintLevel = highestHintUnlocked < 3 ? highestHintUnlocked + 1 : null;
  const isLowTime = timeLeft <= 300;
  const questionTabRefs = useRef([]);

  const handleQuestionTabKeyDown = (event, idx) => {
    if (!problems.length) return;
    let targetIdx = null;
    if (event.key === 'ArrowRight') targetIdx = (idx + 1) % problems.length;
    else if (event.key === 'ArrowLeft') targetIdx = (idx - 1 + problems.length) % problems.length;
    else if (event.key === 'Home') targetIdx = 0;
    else if (event.key === 'End') targetIdx = problems.length - 1;
    if (targetIdx === null) return;
    event.preventDefault();
    onSelectProblem(targetIdx);
    questionTabRefs.current[targetIdx]?.focus();
  };

  return (
    <div className="max-w-[1460px] mx-auto space-y-4">
      {/* Top Assessment Header Bar */}
      <header
        className="rounded-2xl px-4 py-3 flex flex-wrap items-center justify-between gap-3"
        style={{
          background: '#111114',
          border: '1px solid rgba(255, 255, 255, 0.09)',
        }}
      >
        {/* Left: Branding + Save State */}
        <div className="flex items-center gap-3">
          <div
            className="w-8 h-8 rounded-lg flex items-center justify-center"
            style={{
              background: 'rgba(255, 255, 255, 0.07)',
              border: '1px solid rgba(255, 255, 255, 0.12)',
            }}
          >
            <Code2 className="w-4 h-4 text-white" strokeWidth={1.75} />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-[13px] font-semibold tracking-tight text-white">AIVA</span>
              <span className="text-[12px] text-white/35">·</span>
              <span className="text-[12.5px] font-medium text-white/75">Coding Round</span>
            </div>
            <div className="flex items-center gap-1.5 text-[11px] text-white/40">
              {saveState === 'saving' && (
                <>
                  <Loader2 className="w-3 h-3 animate-spin" />
                  <span>Saving draft…</span>
                </>
              )}
              {saveState === 'saved' && (
                <>
                  <Check className="w-3 h-3 text-white/60" />
                  <span>Drafts synced</span>
                </>
              )}
              {saveState === 'local_only' && (
                <>
                  <AlertCircle className="w-3 h-3 text-white/60" />
                  <span>Saved locally (sync pending)</span>
                </>
              )}
              {saveState === 'idle' && <span>Auto-save enabled</span>}
            </div>
          </div>
        </div>

        {/* Center: Question Navigation */}
        <div
          role="tablist"
          aria-label="Problem selector"
          className="flex items-center gap-1.5 flex-wrap"
        >
          {problems.map((prob, idx) => {
            const isActive = idx === currentIndex;
            const verifiedSub = questionSubmissions?.[prob.id];
            const edited = hasModifiedDraft(prob, drafts);
            return (
              <button
                key={prob.id}
                ref={(el) => {
                  questionTabRefs.current[idx] = el;
                }}
                id={`coding-question-tab-${prob.id}`}
                type="button"
                role="tab"
                aria-selected={isActive}
                tabIndex={isActive ? 0 : -1}
                onClick={() => onSelectProblem(idx)}
                onKeyDown={(event) => handleQuestionTabKeyDown(event, idx)}
                data-testid={`question-tab-${idx}`}
                className="px-3 py-1.5 rounded-lg text-[12px] font-medium inline-flex items-center gap-2 transition-colors"
                style={{
                  background: isActive ? '#FFFFFF' : 'rgba(255, 255, 255, 0.04)',
                  color: isActive ? '#000000' : 'rgba(255, 255, 255, 0.78)',
                  border: `1px solid ${
                    isActive ? '#FFFFFF' : 'rgba(255, 255, 255, 0.1)'
                  }`,
                }}
              >
                <span>
                  Q{idx + 1} · {prob.difficulty}
                </span>
                <span className="font-mono text-[11px] opacity-70">{prob.points}</span>
                {verifiedSub ? (
                  <span
                    className="status-dot"
                    title="Submitted for evaluation"
                    style={{ background: isActive ? '#000000' : '#FFFFFF' }}
                  />
                ) : edited ? (
                  <span
                    className="status-dot"
                    title="Edited draft"
                    style={{
                      background: isActive ? 'rgba(0,0,0,0.45)' : 'rgba(255,255,255,0.45)',
                    }}
                  />
                ) : null}
              </button>
            );
          })}
        </div>

        {/* Right: Language Selector, Timer & Finish */}
        <div className="flex items-center gap-2.5 flex-wrap">
          <select
            aria-label="Programming language"
            data-testid="language-selector"
            value={currentLanguage}
            disabled={isLocked || isRunningSamples || isSubmittingQuestion}
            onChange={(event) => onChangeLanguage(event.target.value)}
            className="rounded-lg px-3 py-1.5 text-[12.5px] font-medium text-white focus:outline-none disabled:opacity-50"
            style={{
              background: '#18181d',
              border: '1px solid rgba(255, 255, 255, 0.14)',
            }}
          >
            {LANGUAGE_OPTIONS.map((lang) => (
              <option key={lang.id} value={lang.id} style={{ background: '#111114', color: '#FFFFFF' }}>
                {lang.label} ({lang.runtimeLabel})
              </option>
            ))}
          </select>

          <div
            className="flex items-center gap-2 px-3 py-1.5 rounded-lg"
            style={{
              background: isLowTime ? 'rgba(255, 255, 255, 0.1)' : 'rgba(255, 255, 255, 0.04)',
              border: `1px solid ${
                isLowTime ? 'rgba(255, 255, 255, 0.3)' : 'rgba(255, 255, 255, 0.1)'
              }`,
            }}
          >
            <Clock
              className={`w-3.5 h-3.5 ${isLowTime ? 'text-white animate-soft-pulse' : 'text-white/45'}`}
              strokeWidth={1.6}
            />
            <span
              className="font-mono font-medium text-[13px] text-white"
              data-testid="coding-timer"
            >
              {formatTimer(timeLeft)}
            </span>
          </div>

          <button
            type="button"
            data-testid="get-hint-btn"
            onClick={() => {
              if (!hintsOpen) onToggleHintsOpen(true);
              if (nextHintLevel !== null) {
                onRequestHint(nextHintLevel);
              }
            }}
            disabled={isLocked || isRequestingHint || (nextHintLevel !== null && hintsRemaining <= 0)}
            className="vex-btn-secondary py-1.5 px-3 text-[12px] inline-flex items-center gap-1.5 disabled:opacity-45"
          >
            {isRequestingHint ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Sparkles className="w-3.5 h-3.5" strokeWidth={1.6} />
            )}
            <span>
              {nextHintLevel === null
                ? 'Hints (3/3)'
                : hintsRemaining <= 0
                  ? 'Hint Limit'
                  : `Get Hint · L${nextHintLevel}/3`}
            </span>
          </button>

          <button
            type="button"
            onClick={onRequestFinish}
            disabled={isLocked || isSubmittingAssessment}
            className="vex-btn-primary py-1.5 px-4 text-[12.5px] inline-flex items-center gap-1.5"
          >
            {isSubmittingAssessment && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            Finish Assessment
          </button>
        </div>
      </header>

      {isLowTime && !isLocked && (
        <div
          role="status"
          className="rounded-xl px-4 py-2.5 flex items-center justify-between text-[12.5px] text-white/85"
          style={{
            background: 'rgba(255, 255, 255, 0.05)',
            border: '1px solid rgba(255, 255, 255, 0.16)',
          }}
        >
          <span>Less than 5 minutes remaining. Drafts auto-lock and submit when time expires.</span>
          <span className="font-mono">{formatTimer(timeLeft)}</span>
        </div>
      )}

      {error && (
        <ErrorBanner
          title="Execution / Sync Notice"
          message={error}
          onRetry={onRetryError}
          onDismiss={onDismissError}
        />
      )}

      {/* Responsive Split-Pane Assessment Workspace */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-stretch">
        {/* Left Problem Panel */}
        <section
          role="tabpanel"
          aria-labelledby={currentProblemId ? `coding-question-tab-${currentProblemId}` : undefined}
          className="lg:col-span-5 vex-card-solid overflow-hidden lg:h-[calc(100vh-14.5rem)] lg:min-h-[600px] lg:overflow-y-auto"
        >
          <CodingHintPanel
            problemHints={currentHints}
            hintsRemaining={hintsRemaining}
            hintsLimit={hintsLimit}
            isOpen={hintsOpen}
            onToggleOpen={() => onToggleHintsOpen(!hintsOpen)}
            onRequestHint={(lv) => onRequestHint(lv)}
            isLoading={isRequestingHint}
            error={currentHintError}
            onDismissError={() => currentProblemId && onDismissHintError(currentProblemId)}
            disabled={isLocked}
          />
          <CodingProblemPanel
            problem={currentProblem}
            questionSubmission={currentSubmission}
          />
        </section>

        {/* Right Editor + Bottom Console Stack */}
        <section
          aria-label="Code editor and output console"
          className="lg:col-span-7 vex-card-solid overflow-hidden flex flex-col min-h-[600px] lg:h-[calc(100vh-14.5rem)]"
        >
          <CodingEditor
            code={currentCode}
            language={currentLanguage}
            starterCode={starterCode}
            onChange={(val) => onCodeChange(currentProblemId, currentLanguage, val)}
            onRunSamples={onRunSamples}
            onToggleCustomInput={() => onConsoleTabChange('custom')}
            onSubmitQuestion={onSubmitQuestion}
            onRequestReset={onRequestReset}
            isRunningSamples={isRunningSamples}
            isRunningCustom={isRunningCustom}
            isSubmittingQuestion={isSubmittingQuestion}
            readOnly={isLocked}
            customConsoleActive={consoleTab === 'custom'}
          />

          <CodingConsole
            activeTab={consoleTab}
            onTabChange={onConsoleTabChange}
            sampleRun={currentSampleRun}
            sampleError={currentSampleError}
            customInput={customInput}
            onCustomInputChange={onCustomInputChange}
            customRun={customRunResult}
            customError={customError}
            onRunCustom={onRunCustom}
            questionSubmission={currentSubmission}
            submissionError={submissionError}
            isRunningSamples={isRunningSamples}
            isRunningCustom={isRunningCustom}
            isSubmittingQuestion={isSubmittingQuestion}
            readOnly={isLocked}
          />
        </section>
      </div>
    </div>
  );
};

export default CodingWorkspace;

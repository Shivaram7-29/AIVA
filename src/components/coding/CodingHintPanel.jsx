import React from 'react';
import { Sparkles, Lock, Loader2, ChevronDown, ChevronUp, AlertCircle, X } from 'lucide-react';

const HINT_LEVELS = [
  { level: 1, title: 'Conceptual Direction' },
  { level: 2, title: 'Algorithm & Data Structure' },
  { level: 3, title: 'Implementation Strategy' },
];

const CodingHintPanel = ({
  problemHints = {},
  hintsRemaining = 6,
  hintsLimit = 6,
  isOpen,
  onToggleOpen,
  onRequestHint,
  isLoading,
  error,
  onDismissError,
  disabled = false,
}) => {
  const unlockedLevels = HINT_LEVELS.filter(({ level }) => Boolean(problemHints[String(level)]));
  const highestUnlocked =
    unlockedLevels.length > 0 ? unlockedLevels[unlockedLevels.length - 1].level : 0;
  const nextLevel = highestUnlocked < 3 ? highestUnlocked + 1 : null;
  const quotaExhausted = hintsRemaining <= 0;

  return (
    <section
      aria-label="AI Progressive Hints"
      data-testid="coding-hint-panel"
      className="mx-5 mt-4 rounded-xl overflow-hidden"
      style={{
        background: 'rgba(255, 255, 255, 0.025)',
        border: '1px solid rgba(255, 255, 255, 0.09)',
      }}
    >
      {/* Header Bar */}
      <div
        className="px-4 py-2.5 flex flex-wrap items-center justify-between gap-2"
        style={{
          background: 'rgba(255, 255, 255, 0.03)',
          borderBottom: isOpen ? '1px solid rgba(255, 255, 255, 0.07)' : 'none',
        }}
      >
        <button
          type="button"
          onClick={onToggleOpen}
          className="flex items-center gap-2 text-left text-[12.5px] font-medium text-white hover:text-white/90"
        >
          <Sparkles className="w-3.5 h-3.5 text-white/75" strokeWidth={1.7} />
          <span>AI Progressive Hints</span>
          <span className="text-[11px] font-mono text-white/45">
            ({unlockedLevels.length}/3 unlocked)
          </span>
          {isOpen ? (
            <ChevronUp className="w-3.5 h-3.5 text-white/45" />
          ) : (
            <ChevronDown className="w-3.5 h-3.5 text-white/45" />
          )}
        </button>

        <div className="flex items-center gap-2">
          <span
            className="text-[11px] font-mono text-white/45 px-2 py-0.5 rounded-md"
            style={{ background: 'rgba(255, 255, 255, 0.04)' }}
          >
            {hintsRemaining}/{hintsLimit} left
          </span>

          {nextLevel !== null && (
            <button
              type="button"
              onClick={() => onRequestHint(nextLevel)}
              disabled={disabled || isLoading || quotaExhausted}
              data-testid="hint-panel-request-btn"
              className="vex-btn-secondary py-1 px-2.5 text-[11.5px] inline-flex items-center gap-1.5 disabled:opacity-45"
            >
              {isLoading ? (
                <>
                  <Loader2 className="w-3 h-3 animate-spin" />
                  Generating…
                </>
              ) : quotaExhausted ? (
                'Limit Reached'
              ) : (
                `Unlock Level ${nextLevel}`
              )}
            </button>
          )}
        </div>
      </div>

      {/* Collapsible Content */}
      {isOpen && (
        <div className="p-4 space-y-3 text-[12.5px]">
          <p className="text-[11px] text-white/45 leading-relaxed">
            AI-generated assistance — guidance adapts per problem without revealing full solutions,
            reference code, or hidden tests. Your editor code will not be modified.
          </p>

          {error && (
            <div
              role="alert"
              className="rounded-lg p-2.5 flex items-start gap-2 text-[12px]"
              style={{
                background: 'rgba(255, 255, 255, 0.04)',
                border: '1px solid rgba(255, 255, 255, 0.14)',
              }}
            >
              <AlertCircle className="w-3.5 h-3.5 text-white/70 flex-shrink-0 mt-0.5" />
              <span className="flex-1 text-white/75 leading-relaxed">{error}</span>
              {onDismissError && (
                <button
                  type="button"
                  onClick={onDismissError}
                  aria-label="Dismiss hint error"
                  className="text-white/40 hover:text-white"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
          )}

          {isLoading && (
            <div
              className="rounded-lg px-3 py-2.5 flex items-center gap-2 text-[12px] text-white/65"
              style={{
                background: 'rgba(255, 255, 255, 0.03)',
                border: '1px solid rgba(255, 255, 255, 0.07)',
              }}
            >
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
              <span>Generating Level {nextLevel} AI hint…</span>
            </div>
          )}

          <div className="space-y-2.5">
            {HINT_LEVELS.map(({ level, title }) => {
              const entry = problemHints[String(level)];
              const isNextLocked = !entry && level === nextLevel;
              const isFutureLocked = !entry && nextLevel !== null && level > nextLevel;

              if (entry) {
                return (
                  <div
                    key={level}
                    data-testid={`hint-card-level-${level}`}
                    className="rounded-xl p-3 space-y-1.5"
                    style={{
                      background: 'rgba(255, 255, 255, 0.035)',
                      border: '1px solid rgba(255, 255, 255, 0.1)',
                    }}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span
                          className="text-[10.5px] font-mono px-2 py-0.5 rounded-md text-white"
                          style={{ background: 'rgba(255, 255, 255, 0.1)' }}
                        >
                          Level {level}
                        </span>
                        <span className="text-[12.5px] font-medium text-white">
                          {entry.title || title}
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        {entry.focus_area && (
                          <span className="skill-pill text-[10.5px] py-0.5 px-2">
                            {entry.focus_area}
                          </span>
                        )}
                        <span className="text-[10px] uppercase tracking-wider text-white/35">
                          AI Hint
                        </span>
                      </div>
                    </div>
                    <p className="text-[12.5px] text-white/75 leading-relaxed whitespace-pre-line">
                      {entry.hint}
                    </p>
                  </div>
                );
              }

              return (
                <div
                  key={level}
                  className="rounded-xl px-3 py-2.5 flex items-center justify-between gap-3"
                  style={{
                    background: 'rgba(255, 255, 255, 0.015)',
                    border: '1px solid rgba(255, 255, 255, 0.06)',
                  }}
                >
                  <div className="flex items-center gap-2 text-white/50">
                    <Lock className="w-3.5 h-3.5 text-white/35" />
                    <span className="text-[12px]">
                      Level {level} · {title}
                    </span>
                  </div>

                  {isNextLocked ? (
                    <button
                      type="button"
                      onClick={() => onRequestHint(level)}
                      disabled={disabled || isLoading || quotaExhausted}
                      data-testid={`unlock-hint-level-${level}`}
                      className="text-[11.5px] font-medium text-white/85 hover:text-white disabled:opacity-40 px-2.5 py-1 rounded-md"
                      style={{
                        background: 'rgba(255, 255, 255, 0.07)',
                        border: '1px solid rgba(255, 255, 255, 0.12)',
                      }}
                    >
                      {quotaExhausted ? 'Limit Reached' : `Request Level ${level}`}
                    </button>
                  ) : (
                    <span className="text-[11px] text-white/30">
                      {isFutureLocked ? `Unlock Level ${level - 1} first` : 'Locked'}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
};

export default CodingHintPanel;

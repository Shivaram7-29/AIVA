import React, { useState } from 'react';
import { Check, Copy, Cpu, HardDrive, Lock } from 'lucide-react';
import { formatVerdictLabel, getDifficultyPillStyle } from './codingApi';

const CodingProblemPanel = ({ problem, questionSubmission }) => {
  const [copiedKey, setCopiedKey] = useState(null);

  if (!problem) return null;

  const handleCopy = async (text, key) => {
    try {
      await navigator.clipboard.writeText(text || '');
      setCopiedKey(key);
      window.setTimeout(() => {
        setCopiedKey((prev) => (prev === key ? null : prev));
      }, 1500);
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  };

  const memoryMb = Math.round((Number(problem.memory_limit_kb || 262144) / 1024) * 10) / 10;
  const samples = Array.isArray(problem.sample_test_cases) ? problem.sample_test_cases : [];

  return (
    <div className="p-5 space-y-6 text-[13px]">
      {/* Title & Metadata */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className="text-[11px] font-medium px-2.5 py-0.5 rounded-md"
            style={getDifficultyPillStyle(problem.difficulty)}
          >
            {problem.difficulty}
          </span>
          <span className="skill-pill text-[11px]">{problem.topic}</span>
          <span
            className="text-[11px] font-mono px-2.5 py-0.5 rounded-md text-white/80"
            style={{
              background: 'rgba(255, 255, 255, 0.05)',
              border: '1px solid rgba(255, 255, 255, 0.1)',
            }}
          >
            {problem.points} pts
          </span>
          {questionSubmission && (
            <span
              className="text-[11px] font-medium px-2.5 py-0.5 rounded-md ml-auto"
              style={{
                background:
                  questionSubmission.evaluation_status === 'solved'
                    ? 'rgba(255, 255, 255, 0.14)'
                    : 'rgba(255, 255, 255, 0.06)',
                color: '#FFFFFF',
                border: '1px solid rgba(255, 255, 255, 0.2)',
              }}
            >
              {formatVerdictLabel(questionSubmission.evaluation_status)} ·{' '}
              {questionSubmission.score}/{questionSubmission.max_points} pts
            </span>
          )}
        </div>

        <h2 className="text-[20px] font-medium text-white tracking-tight leading-snug">
          {problem.title}
        </h2>

        <div className="flex flex-wrap items-center gap-4 text-[11px] text-white/45 font-mono">
          <span className="inline-flex items-center gap-1.5">
            <Cpu className="w-3.5 h-3.5 text-white/40" />
            CPU {problem.time_limit_seconds}s
          </span>
          <span className="inline-flex items-center gap-1.5">
            <HardDrive className="w-3.5 h-3.5 text-white/40" />
            Mem {memoryMb} MB
          </span>
          <span className="inline-flex items-center gap-1.5">
            <Lock className="w-3.5 h-3.5 text-white/40" />
            {problem.hidden_test_count} Hidden Tests
          </span>
        </div>
      </div>

      {/* Problem Statement */}
      <div className="space-y-2">
        <h3 className="kicker">Description</h3>
        <p className="text-[13.5px] text-white/80 leading-relaxed whitespace-pre-line">
          {problem.statement}
        </p>
      </div>

      {/* Input / Output Formats */}
      <div className="space-y-3">
        <div
          className="rounded-xl p-3.5 space-y-1.5"
          style={{
            background: 'rgba(255, 255, 255, 0.025)',
            border: '1px solid rgba(255, 255, 255, 0.07)',
          }}
        >
          <span className="kicker">Input Format</span>
          <p className="text-[12.5px] text-white/70 leading-relaxed whitespace-pre-line">
            {problem.input_format}
          </p>
        </div>
        <div
          className="rounded-xl p-3.5 space-y-1.5"
          style={{
            background: 'rgba(255, 255, 255, 0.025)',
            border: '1px solid rgba(255, 255, 255, 0.07)',
          }}
        >
          <span className="kicker">Output Format</span>
          <p className="text-[12.5px] text-white/70 leading-relaxed whitespace-pre-line">
            {problem.output_format}
          </p>
        </div>
      </div>

      {/* Constraints */}
      {Array.isArray(problem.constraints) && problem.constraints.length > 0 && (
        <div className="space-y-2">
          <h3 className="kicker">Constraints</h3>
          <ul className="space-y-1.5">
            {problem.constraints.map((rule, idx) => (
              <li
                key={idx}
                className="text-[12px] font-mono text-white/70 px-3 py-1.5 rounded-lg"
                style={{
                  background: 'rgba(255, 255, 255, 0.03)',
                  border: '1px solid rgba(255, 255, 255, 0.06)',
                }}
              >
                {rule}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Visible Sample Test Cases */}
      <div className="space-y-3">
        <h3 className="kicker">Sample Examples</h3>
        {samples.map((sample, idx) => {
          const inKey = `in-${problem.id}-${idx}`;
          const outKey = `out-${problem.id}-${idx}`;
          return (
            <div
              key={idx}
              className="rounded-xl p-4 space-y-3"
              style={{
                background: 'rgba(255, 255, 255, 0.025)',
                border: '1px solid rgba(255, 255, 255, 0.08)',
              }}
            >
              <p className="text-[12px] font-medium text-white/80">Example {idx + 1}</p>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] uppercase tracking-wider text-white/40">Input</span>
                  <button
                    type="button"
                    onClick={() => handleCopy(sample.input, inKey)}
                    className="inline-flex items-center gap-1 text-[11px] text-white/50 hover:text-white px-2 py-0.5 rounded-md"
                    style={{ background: 'rgba(255, 255, 255, 0.05)' }}
                  >
                    {copiedKey === inKey ? (
                      <>
                        <Check className="w-3 h-3" /> Copied
                      </>
                    ) : (
                      <>
                        <Copy className="w-3 h-3" /> Copy Input
                      </>
                    )}
                  </button>
                </div>
                <pre
                  className="text-[12px] font-mono text-white/85 p-2.5 rounded-lg overflow-x-auto leading-relaxed m-0"
                  style={{
                    background: '#08080a',
                    border: '1px solid rgba(255, 255, 255, 0.06)',
                  }}
                >
                  {sample.input}
                </pre>
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] uppercase tracking-wider text-white/40">
                    Expected Output
                  </span>
                  <button
                    type="button"
                    onClick={() => handleCopy(sample.expected_output, outKey)}
                    className="inline-flex items-center gap-1 text-[11px] text-white/50 hover:text-white px-2 py-0.5 rounded-md"
                    style={{ background: 'rgba(255, 255, 255, 0.05)' }}
                  >
                    {copiedKey === outKey ? (
                      <>
                        <Check className="w-3 h-3" /> Copied
                      </>
                    ) : (
                      <>
                        <Copy className="w-3 h-3" /> Copy Output
                      </>
                    )}
                  </button>
                </div>
                <pre
                  className="text-[12px] font-mono text-white/85 p-2.5 rounded-lg overflow-x-auto leading-relaxed m-0"
                  style={{
                    background: '#08080a',
                    border: '1px solid rgba(255, 255, 255, 0.06)',
                  }}
                >
                  {sample.expected_output}
                </pre>
              </div>

              {sample.explanation && (
                <p className="text-[12px] text-white/50 leading-relaxed pt-1">
                  <span className="text-white/70 font-medium">Explanation: </span>
                  {sample.explanation}
                </p>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};

export default CodingProblemPanel;

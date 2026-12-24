import React, { useMemo } from 'react';
import CodeMirror, { EditorView } from '@uiw/react-codemirror';
import { python } from '@codemirror/lang-python';
import { java } from '@codemirror/lang-java';
import { cpp } from '@codemirror/lang-cpp';
import { javascript } from '@codemirror/lang-javascript';
import { RotateCcw, Play, Terminal, CheckCircle2, Loader2 } from 'lucide-react';
import { LANGUAGE_META_BY_ID } from './codingApi';

const vexEditorTheme = EditorView.theme(
  {
    '&': {
      backgroundColor: '#0c0c0f',
      color: '#f4f4f6',
      fontSize: '13.5px',
      fontFamily:
        'ui-monospace, SFMono-Regular, "Cascadia Code", "JetBrains Mono", Menlo, Monaco, Consolas, monospace',
      height: '100%',
    },
    '.cm-scroller': {
      overflow: 'auto',
      lineHeight: '1.6',
      fontFamily: 'inherit',
    },
    '.cm-content': {
      caretColor: '#ffffff',
      padding: '12px 0',
    },
    '.cm-cursor, .cm-dropCursor': {
      borderLeftColor: '#ffffff',
      borderLeftWidth: '1.5px',
    },
    '&.cm-focused .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection': {
      backgroundColor: 'rgba(255, 255, 255, 0.16)',
    },
    '.cm-activeLine': {
      backgroundColor: 'rgba(255, 255, 255, 0.035)',
    },
    '.cm-gutters': {
      backgroundColor: '#0a0a0d',
      color: 'rgba(255, 255, 255, 0.28)',
      borderRight: '1px solid rgba(255, 255, 255, 0.07)',
      minWidth: '46px',
    },
    '.cm-activeLineGutter': {
      backgroundColor: 'rgba(255, 255, 255, 0.06)',
      color: 'rgba(255, 255, 255, 0.78)',
    },
    '.cm-foldPlaceholder': {
      backgroundColor: 'rgba(255, 255, 255, 0.08)',
      color: 'rgba(255, 255, 255, 0.65)',
      border: '1px solid rgba(255, 255, 255, 0.12)',
    },
  },
  { dark: true },
);

const getLanguageExtension = (language) => {
  switch (language) {
    case 'java':
      return java();
    case 'cpp':
      return cpp();
    case 'javascript':
      return javascript();
    case 'python':
    default:
      return python();
  }
};

const CodingEditor = ({
  code,
  language,
  starterCode,
  onChange,
  onRunSamples,
  onToggleCustomInput,
  onSubmitQuestion,
  onRequestReset,
  isRunningSamples,
  isRunningCustom,
  isSubmittingQuestion,
  readOnly = false,
  customConsoleActive = false,
}) => {
  const langMeta = LANGUAGE_META_BY_ID[language] || LANGUAGE_META_BY_ID.python;
  const isModified = (code || '').trim() !== (starterCode || '').trim();
  const isBusy = Boolean(isRunningSamples || isRunningCustom || isSubmittingQuestion);

  const extensions = useMemo(
    () => [getLanguageExtension(language), vexEditorTheme],
    [language],
  );

  const handleEditorKeyDown = (event) => {
    if (!(event.ctrlKey || event.metaKey) || event.key !== 'Enter') return;
    event.preventDefault();
    event.stopPropagation();
    if (readOnly || isBusy) return;
    if (event.shiftKey) {
      if (onSubmitQuestion) onSubmitQuestion();
    } else if (onRunSamples) {
      onRunSamples();
    }
  };

  return (
    <div className="flex flex-col flex-1 min-h-0">
      {/* Editor Header Toolbar */}
      <div
        className="px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 border-b"
        style={{
          background: '#0f0f13',
          borderColor: 'rgba(255, 255, 255, 0.08)',
        }}
      >
        <div className="flex items-center gap-3 min-w-0">
          <span
            className="text-[12px] font-mono text-white/80 px-2.5 py-1 rounded-md"
            style={{
              background: 'rgba(255, 255, 255, 0.05)',
              border: '1px solid rgba(255, 255, 255, 0.08)',
            }}
          >
            {langMeta.fileName}
          </span>
          <span className="text-[11px] text-white/35 hidden xl:inline">
            Ctrl+Enter Run · Ctrl+Shift+Enter Submit
          </span>
        </div>

        <button
          type="button"
          onClick={onRequestReset}
          disabled={readOnly || isBusy || !isModified}
          className="inline-flex items-center gap-1.5 text-[12px] text-white/60 hover:text-white disabled:opacity-35 px-2.5 py-1 rounded-lg"
          style={{
            background: 'rgba(255, 255, 255, 0.04)',
            border: '1px solid rgba(255, 255, 255, 0.08)',
          }}
        >
          <RotateCcw className="w-3.5 h-3.5" strokeWidth={1.6} />
          Reset Starter
        </button>
      </div>

      {/* CodeMirror 6 Editor Surface */}
      <div
        className="flex-1 min-h-[260px] overflow-hidden"
        data-testid="coding-editor-wrapper"
        onKeyDownCapture={handleEditorKeyDown}
      >
        <CodeMirror
          value={code}
          height="100%"
          theme="dark"
          extensions={extensions}
          readOnly={readOnly}
          editable={!readOnly}
          indentWithTab={true}
          basicSetup={{
            lineNumbers: true,
            highlightActiveLineGutter: true,
            highlightSpecialChars: true,
            history: true,
            foldGutter: true,
            drawSelection: true,
            dropCursor: true,
            allowMultipleSelections: false,
            indentOnInput: true,
            syntaxHighlighting: true,
            bracketMatching: true,
            closeBrackets: true,
            autocompletion: true,
            highlightActiveLine: true,
            tabSize: langMeta.tabSize,
          }}
          onChange={(value) => {
            if (!readOnly && onChange) {
              onChange(value);
            }
          }}
          style={{ height: '100%' }}
        />
      </div>

      {/* Execution Action Bar */}
      <div
        className="px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-b"
        style={{
          background: '#0f0f13',
          borderColor: 'rgba(255, 255, 255, 0.08)',
        }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onRunSamples}
            disabled={readOnly || isBusy}
            className="vex-btn-secondary py-2 px-3.5 text-[12.5px] inline-flex items-center gap-1.5"
          >
            {isRunningSamples ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Play className="w-3.5 h-3.5" fill="currentColor" strokeWidth={1.5} />
            )}
            Run Samples
          </button>

          <button
            type="button"
            onClick={onToggleCustomInput}
            disabled={readOnly}
            className="vex-btn-secondary py-2 px-3.5 text-[12.5px] inline-flex items-center gap-1.5"
            style={
              customConsoleActive
                ? {
                    background: 'rgba(255, 255, 255, 0.08)',
                    borderColor: 'rgba(255, 255, 255, 0.25)',
                  }
                : undefined
            }
          >
            <Terminal className="w-3.5 h-3.5" strokeWidth={1.6} />
            Custom Input
          </button>
        </div>

        <button
          type="button"
          onClick={onSubmitQuestion}
          disabled={readOnly || isBusy}
          className="vex-btn-primary py-2 px-4 text-[12.5px] inline-flex items-center gap-1.5"
        >
          {isSubmittingQuestion ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : (
            <CheckCircle2 className="w-3.5 h-3.5" strokeWidth={1.8} />
          )}
          Submit Solution
        </button>
      </div>
    </div>
  );
};

export default CodingEditor;

import React, { useEffect, useRef } from 'react';
import { motion as Motion, AnimatePresence } from 'framer-motion';
import { AlertTriangle, X, Loader2 } from 'lucide-react';

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

const CodingConfirmModal = ({
  open,
  title,
  description,
  warning,
  stats = [],
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  isBusy = false,
  onConfirm,
  onCancel,
}) => {
  const modalPanelRef = useRef(null);
  const cancelButtonRef = useRef(null);
  const previousFocusRef = useRef(null);
  const wasOpenRef = useRef(false);

  useEffect(() => {
    if (open && !wasOpenRef.current) {
      previousFocusRef.current = document.activeElement;
      wasOpenRef.current = true;
      const timer = window.setTimeout(() => {
        const panel = modalPanelRef.current;
        if (!panel) return;
        const target =
          cancelButtonRef.current && !cancelButtonRef.current.disabled
            ? cancelButtonRef.current
            : panel.querySelector(FOCUSABLE_SELECTOR) || panel;
        if (target && typeof target.focus === 'function') {
          target.focus();
        }
      }, 20);
      return () => window.clearTimeout(timer);
    }

    if (!open && wasOpenRef.current) {
      wasOpenRef.current = false;
      const prev = previousFocusRef.current;
      previousFocusRef.current = null;
      if (prev && typeof prev.focus === 'function' && document.contains(prev)) {
        prev.focus();
      }
    }
    return undefined;
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const handleKeyDown = (event) => {
      if (event.key === 'Escape') {
        if (!isBusy) onCancel();
        return;
      }
      if (event.key !== 'Tab') return;
      const panel = modalPanelRef.current;
      if (!panel) return;
      const focusables = Array.from(panel.querySelectorAll(FOCUSABLE_SELECTOR));
      if (focusables.length === 0) {
        event.preventDefault();
        panel.focus();
        return;
      }
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (event.shiftKey) {
        if (document.activeElement === first || !panel.contains(document.activeElement)) {
          event.preventDefault();
          last.focus();
        }
      } else if (document.activeElement === last || !panel.contains(document.activeElement)) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [open, isBusy, onCancel]);

  return (
    <AnimatePresence>
      {open && (
        <Motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18 }}
          role="dialog"
          aria-modal="true"
          aria-labelledby="coding-confirm-modal-title"
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-sm"
          onClick={() => {
            if (!isBusy) onCancel();
          }}
        >
          <Motion.div
            ref={modalPanelRef}
            tabIndex={-1}
            initial={{ opacity: 0, scale: 0.97, y: 8 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.97, y: 8 }}
            transition={{ duration: 0.2, ease: 'easeOut' }}
            className="w-full max-w-[460px] rounded-2xl p-6 focus:outline-none"
            style={{
              background: '#111114',
              border: '1px solid rgba(255, 255, 255, 0.14)',
              boxShadow: '0 24px 60px rgba(0, 0, 0, 0.7)',
            }}
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <span className="kicker">Confirmation</span>
                <h2
                  id="coding-confirm-modal-title"
                  className="text-[18px] font-medium text-white tracking-tight mt-1"
                >
                  {title}
                </h2>
              </div>
              <button
                type="button"
                onClick={onCancel}
                disabled={isBusy}
                aria-label="Close modal"
                className="p-1.5 rounded-lg text-white/40 hover:text-white disabled:opacity-40"
                style={{ background: 'rgba(255, 255, 255, 0.04)' }}
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {description && (
              <p className="text-[13px] text-white/60 mt-3 leading-relaxed">
                {description}
              </p>
            )}

            {stats.length > 0 && (
              <div
                className="mt-4 rounded-xl divide-y"
                style={{
                  background: 'rgba(255, 255, 255, 0.03)',
                  border: '1px solid rgba(255, 255, 255, 0.08)',
                  borderColor: 'rgba(255, 255, 255, 0.08)',
                }}
              >
                {stats.map((item) => (
                  <div
                    key={item.label}
                    className="flex items-center justify-between px-3.5 py-2.5 text-[13px]"
                    style={{ borderColor: 'rgba(255, 255, 255, 0.06)' }}
                  >
                    <span className="text-white/50">{item.label}</span>
                    <span className="font-mono font-medium text-white">{item.value}</span>
                  </div>
                ))}
              </div>
            )}

            {warning && (
              <div
                className="mt-4 rounded-xl p-3 flex items-start gap-2.5"
                style={{
                  background: 'rgba(255, 255, 255, 0.04)',
                  border: '1px solid rgba(255, 255, 255, 0.1)',
                }}
              >
                <AlertTriangle className="w-4 h-4 text-white/75 flex-shrink-0 mt-0.5" strokeWidth={1.75} />
                <p className="text-[12px] text-white/65 leading-relaxed">{warning}</p>
              </div>
            )}

            <div className="mt-6 flex items-center justify-end gap-2.5">
              <button
                ref={cancelButtonRef}
                type="button"
                onClick={onCancel}
                disabled={isBusy}
                className="vex-btn-secondary py-2.5 px-4 text-[13px]"
              >
                {cancelLabel}
              </button>
              <button
                type="button"
                onClick={onConfirm}
                disabled={isBusy}
                className="vex-btn-primary py-2.5 px-5 text-[13px] inline-flex items-center gap-2"
              >
                {isBusy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                {confirmLabel}
              </button>
            </div>
          </Motion.div>
        </Motion.div>
      )}
    </AnimatePresence>
  );
};

export default CodingConfirmModal;

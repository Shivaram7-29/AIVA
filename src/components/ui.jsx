import React, { useEffect } from 'react';
import { motion as Motion, AnimatePresence } from 'framer-motion';
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Info,
  X,
  RefreshCw,
} from 'lucide-react';
import {
  backdropVariants,
  useIsReducedMotion,
  useMagnetic,
  useVexMotion,
} from '../lib/motion';

/* ============================================================================
 * PlacementAI (AIVA) — VEX Cinematic UI Primitives
 * Tactile controls, magnetic CTAs, spring toggles, blur-settle overlays,
 * countdown toasts, and semantic status primitives.
 * ========================================================================== */

const STATUS_META = {
  error: {
    icon: AlertCircle,
    bg: 'var(--color-error-soft)',
    border: 'var(--color-error-border)',
    fg: 'var(--color-error)',
    role: 'alert',
  },
  warning: {
    icon: AlertTriangle,
    bg: 'var(--color-warning-soft)',
    border: 'var(--color-warning-border)',
    fg: 'var(--color-warning)',
    role: 'alert',
  },
  success: {
    icon: CheckCircle2,
    bg: 'var(--color-success-soft)',
    border: 'var(--color-success-border)',
    fg: 'var(--color-success)',
    role: 'status',
  },
  info: {
    icon: Info,
    bg: 'var(--color-info-soft)',
    border: 'var(--color-info-border)',
    fg: 'var(--color-info)',
    role: 'status',
  },
};

/* ── Button — optional magnetic pull, sheen sweep & morphing spinner ─────── */
const BUTTON_VARIANTS = {
  primary: 'vex-btn-primary vex-btn-sheen',
  secondary: 'vex-btn-secondary',
  pill: 'vex-btn-pill-primary vex-btn-sheen',
  ghost: 'vex-btn-ghost',
  danger: 'vex-btn-danger',
  icon: 'vex-btn-icon',
};

const BUTTON_SIZES = {
  sm: 'px-3.5 py-2 text-[13px]',
  md: '',
  lg: 'px-6 py-3.5 text-[15px]',
};

export const Button = ({
  variant = 'primary',
  size = 'md',
  type = 'button',
  loading = false,
  disabled = false,
  fullWidth = false,
  magnetic = false,
  leftIcon: LeftIcon,
  rightIcon: RightIcon,
  className = '',
  children,
  onPointerMove,
  onPointerLeave,
  ...props
}) => {
  const variantClass = BUTTON_VARIANTS[variant] || BUTTON_VARIANTS.primary;
  const sizeClass = variant === 'icon' ? '' : BUTTON_SIZES[size] || '';
  const spinnerBorder =
    variant === 'primary' || variant === 'pill'
      ? 'border-black/25 border-t-black'
      : 'border-white/25 border-t-white';
  const reduced = useIsReducedMotion();
  const mag = useMagnetic({
    strength: 0.16,
    maxOffset: 5,
    disabled: !magnetic || disabled || loading,
  });

  const handlePointerMove = (e) => {
    if (mag.onPointerMove) mag.onPointerMove(e);
    if (onPointerMove) onPointerMove(e);
  };

  const handlePointerLeave = (e) => {
    if (mag.onPointerLeave) mag.onPointerLeave(e);
    if (onPointerLeave) onPointerLeave(e);
  };

  const buttonNode = (
    <button
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      onPointerMove={magnetic ? handlePointerMove : onPointerMove}
      onPointerLeave={magnetic ? handlePointerLeave : onPointerLeave}
      className={`${variantClass} ${sizeClass} ${fullWidth ? 'w-full' : ''} ${className}`.trim()}
      {...props}
    >
      <AnimatePresence mode="wait" initial={false}>
        {loading ? (
          <Motion.span
            key="loading"
            initial={reduced ? { opacity: 0 } : { opacity: 0, scale: 0.78 }}
            animate={reduced ? { opacity: 1 } : { opacity: 1, scale: 1 }}
            exit={reduced ? { opacity: 0 } : { opacity: 0, scale: 0.78 }}
            transition={{ duration: reduced ? 0.08 : 0.16 }}
            className="inline-flex items-center justify-center"
          >
            <span
              aria-hidden="true"
              className={`w-4 h-4 rounded-full border-2 animate-spin ${spinnerBorder}`}
            />
          </Motion.span>
        ) : (
          <Motion.span
            key="content"
            initial={reduced ? { opacity: 0 } : { opacity: 0, y: 2 }}
            animate={reduced ? { opacity: 1 } : { opacity: 1, y: 0 }}
            exit={reduced ? { opacity: 0 } : { opacity: 0, y: -2 }}
            transition={{ duration: reduced ? 0.08 : 0.16 }}
            className="inline-flex items-center justify-center gap-2"
          >
            {LeftIcon && <LeftIcon className="w-4 h-4 flex-shrink-0" strokeWidth={1.7} />}
            {children}
            {RightIcon && <RightIcon className="w-4 h-4 flex-shrink-0" strokeWidth={1.7} />}
          </Motion.span>
        )}
      </AnimatePresence>
    </button>
  );

  if (!magnetic) return buttonNode;

  return (
    <Motion.div
      style={mag.style}
      className={fullWidth ? 'w-full' : 'inline-flex flex-shrink-0'}
    >
      {buttonNode}
    </Motion.div>
  );
};

/* ── Card — standardized elevation wrapper ───────────────────────────────── */
const CARD_VARIANTS = {
  glass: 'vex-card',
  static: 'vex-card-static',
  solid: 'vex-card-solid',
  liquid: 'liquid-glass rounded-2xl',
  inset: 'vex-card-inset',
};

export const Card = ({
  variant = 'glass',
  className = '',
  children,
  ...props
}) => (
  <div
    className={`${CARD_VARIANTS[variant] || CARD_VARIANTS.glass} ${className}`.trim()}
    {...props}
  >
    {children}
  </div>
);

/* ── Badge — monochrome or semantic status indicator + optional live pulse ─ */
const BADGE_VARIANTS = {
  neutral: 'vex-badge-neutral',
  success: 'vex-badge-success',
  warning: 'vex-badge-warning',
  error: 'vex-badge-error',
  info: 'vex-badge-info',
};

const BADGE_DOT_COLORS = {
  neutral: 'var(--color-muted)',
  success: 'var(--color-success)',
  warning: 'var(--color-warning)',
  error: 'var(--color-error)',
  info: 'var(--color-info)',
};

export const Badge = ({
  variant = 'neutral',
  dot = false,
  pulse = false,
  className = '',
  children,
  ...props
}) => {
  const dotColor = BADGE_DOT_COLORS[variant] || BADGE_DOT_COLORS.neutral;
  return (
    <span
      className={`vex-badge ${BADGE_VARIANTS[variant] || BADGE_VARIANTS.neutral} ${className}`.trim()}
      {...props}
    >
      {dot && (
        <span
          aria-hidden="true"
          className={pulse ? 'vex-pulse-ring' : 'inline-flex'}
          style={{ color: dotColor }}
        >
          <span className="status-dot" style={{ background: dotColor }} />
        </span>
      )}
      {children}
    </span>
  );
};

/* ── FormField, Input, Textarea, Select ──────────────────────────────────── */
export const FormField = ({
  label,
  htmlFor,
  helperText,
  error,
  className = '',
  children,
}) => (
  <div className={className}>
    {label && (
      <label htmlFor={htmlFor} className="vex-label">
        {label}
      </label>
    )}
    {children}
    <AnimatePresence initial={false} mode="wait">
      {error ? (
        <Motion.p
          key={`err-${error}`}
          initial={{ opacity: 0, y: -3 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -2 }}
          transition={{ duration: 0.16 }}
          className="vex-field-error mt-1.5"
          role="alert"
        >
          <AlertCircle className="w-3.5 h-3.5 flex-shrink-0" strokeWidth={2} />
          <span>{error}</span>
        </Motion.p>
      ) : (
        helperText && (
          <p key="helper" className="vex-helper-text mt-1.5">
            {helperText}
          </p>
        )
      )}
    </AnimatePresence>
  </div>
);

export const Input = ({
  leftIcon: LeftIcon,
  rightSlot,
  error = false,
  className = '',
  ...props
}) => (
  <div className="relative">
    {LeftIcon && (
      <LeftIcon
        aria-hidden="true"
        className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-2"
        strokeWidth={1.7}
      />
    )}
    <input
      aria-invalid={error || undefined}
      className={`vex-input ${LeftIcon ? 'vex-input-icon-left' : ''} ${
        rightSlot ? 'vex-input-icon-right' : ''
      } ${className}`.trim()}
      {...props}
    />
    {rightSlot && (
      <div className="absolute right-2.5 top-1/2 -translate-y-1/2 flex items-center">
        {rightSlot}
      </div>
    )}
  </div>
);

export const Textarea = ({ error = false, className = '', ...props }) => (
  <textarea
    aria-invalid={error || undefined}
    className={`vex-textarea ${className}`.trim()}
    {...props}
  />
);

export const Select = ({ error = false, className = '', children, ...props }) => (
  <select
    aria-invalid={error || undefined}
    className={`vex-select ${className}`.trim()}
    {...props}
  >
    {children}
  </select>
);

/* ── SegmentedTabs — morphing pill + subtle glow trail (layoutId) ────────── */
export const SegmentedTabs = ({
  options = [],
  value,
  onChange,
  layoutId = 'vex-segmented-pill',
  ariaLabel,
  className = '',
}) => {
  const { pillTransition } = useVexMotion();

  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={`vex-tab-list ${className}`.trim()}
    >
      {options.map((opt) => {
        const isActive = value === opt.value;
        return (
          <button
            key={opt.value}
            type="button"
            role="tab"
            aria-selected={isActive}
            data-active={isActive}
            disabled={opt.disabled}
            onClick={() => onChange(opt.value)}
            className="vex-tab"
          >
            {isActive && (
              <Motion.span
                layoutId={layoutId}
                aria-hidden="true"
                className="vex-tab-indicator"
                transition={pillTransition}
              />
            )}
            <span className="relative z-10">{opt.label}</span>
          </button>
        );
      })}
    </div>
  );
};

/* ── ErrorBanner — inline, dismissible, micro-blur semantic alert ────────── */
export const ErrorBanner = ({
  message,
  onDismiss,
  onRetry,
  title = 'Something went wrong',
  variant = 'error',
}) => {
  const vexMotion = useVexMotion();
  if (!message) return null;
  const meta = STATUS_META[variant] || STATUS_META.error;
  const StatusIcon = meta.icon;

  return (
    <Motion.div
      variants={vexMotion.banner}
      initial="hidden"
      animate="visible"
      exit="exit"
      role={meta.role}
      className="vex-banner p-4 flex items-start gap-3"
      style={{
        background: meta.bg,
        border: `1px solid ${meta.border}`,
      }}
    >
      <div
        className="w-8 h-8 rounded-lg flex items-center justify-center flex-shrink-0"
        style={{
          background: 'rgba(0, 0, 0, 0.24)',
          border: `1px solid ${meta.border}`,
        }}
      >
        <StatusIcon className="w-4 h-4" strokeWidth={2} style={{ color: meta.fg }} />
      </div>
      <div className="flex-1 min-w-0">
        <p className="text-[13px] font-medium text-ink">{title}</p>
        <p className="text-[12.5px] text-ink-soft/85 mt-0.5 leading-relaxed">
          {message}
        </p>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="mt-2.5 inline-flex items-center gap-1.5 text-[12px] font-medium text-ink px-2.5 py-1.5 rounded-lg border border-line bg-white/[0.06] hover:bg-white/[0.11] transition-colors cursor-pointer"
          >
            <RefreshCw className="w-3 h-3" strokeWidth={2} />
            Try again
          </button>
        )}
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss"
          className="vex-btn-icon text-ink-soft/75 hover:text-ink"
        >
          <X className="w-4 h-4" />
        </button>
      )}
    </Motion.div>
  );
};

/* ── PageHeader — consistent heading hierarchy across pages ──────────────── */
export const PageHeader = ({ kicker, title, subtitle, actions }) => {
  const vexMotion = useVexMotion();
  return (
    <Motion.div
      variants={vexMotion.blurReveal}
      initial="hidden"
      animate="visible"
      className="flex flex-col md:flex-row md:items-end md:justify-between gap-4"
    >
      <div>
        {kicker && <span className="kicker">{kicker}</span>}
        <h1 className="vex-page-title mt-2">{title}</h1>
        {subtitle && (
          <p className="text-[14px] text-muted mt-2 leading-relaxed max-w-[640px]">
            {subtitle}
          </p>
        )}
      </div>
      {actions && <div className="flex items-center gap-2.5 flex-shrink-0">{actions}</div>}
    </Motion.div>
  );
};

/* ── LoadingState — centered minimal loader ──────────────────────────────── */
export const LoadingState = ({ message = 'Loading…', subMessage, size = 'md' }) => {
  const spinnerSize = size === 'sm' ? 'w-8 h-8 border-2' : 'w-11 h-11 border-[3px]';
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex flex-col items-center justify-center py-20 gap-4"
    >
      <div className={`vex-spinner ${spinnerSize}`} />
      <div className="text-center">
        <p className="text-[14px] font-medium text-ink">{message}</p>
        {subMessage && <p className="text-[12.5px] text-muted mt-1">{subMessage}</p>}
      </div>
    </div>
  );
};

/* ── Skeleton — subtle shimmering placeholder ────────────────────────────── */
export const Skeleton = ({ className = 'h-4 w-full' }) => (
  <div aria-hidden="true" className={`vex-skeleton ${className}`.trim()} />
);

/* ── StatCard — tabular metric card with bottom hairline progress sweep ──── */
export const StatCard = ({ label, value, sublabel, icon: Icon, badge, live = false }) => (
  <div className="vex-card relative overflow-hidden p-5 flex flex-col justify-between h-full">
    <div className="flex items-start justify-between gap-3">
      <div className="flex items-center gap-2">
        <p className="vex-stat-value">{value}</p>
        {live && (
          <span
            aria-hidden="true"
            className="vex-pulse-ring text-ink-soft/75 mt-0.5"
          >
            <span className="status-dot bg-ink" />
          </span>
        )}
      </div>
      {Icon && (
        <div className="vex-icon-well w-8 h-8 rounded-lg flex items-center justify-center flex-shrink-0">
          <Icon className="w-4 h-4 text-muted" strokeWidth={1.6} />
        </div>
      )}
    </div>
    <div className="mt-3 flex items-end justify-between gap-2">
      <div>
        <p className="text-[12.5px] font-medium text-ink-soft/85">{label}</p>
        {sublabel && <p className="vex-caption mt-0.5">{sublabel}</p>}
      </div>
      {badge}
    </div>
    <span aria-hidden="true" className="vex-stat-hairline" />
  </div>
);

/* ── ScoreRing — monochrome (or semantic-toned) circular progress ────────── */
const RING_TONE = {
  neutral: 'var(--color-ink)',
  success: 'var(--color-success)',
  warning: 'var(--color-warning)',
  error: 'var(--color-error)',
  info: 'var(--color-info)',
};

export const ScoreRing = ({
  value,
  max = 100,
  size = 120,
  stroke = 6,
  label,
  tone = 'neutral',
}) => {
  const reduced = useIsReducedMotion();
  const pct = Math.max(0, Math.min(1, value / max));
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference - pct * circumference;
  const strokeColor = RING_TONE[tone] || RING_TONE.neutral;

  return (
    <div className="flex flex-col items-center gap-2">
      <div className="relative" style={{ width: size, height: size }}>
        <svg className="-rotate-90" width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
          <circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            stroke="rgba(255,255,255,0.1)"
            strokeWidth={stroke}
          />
          <Motion.circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            stroke={strokeColor}
            strokeWidth={stroke}
            strokeLinecap="round"
            strokeDasharray={circumference}
            initial={reduced ? { strokeDashoffset: offset } : { strokeDashoffset: circumference }}
            animate={{ strokeDashoffset: offset }}
            transition={reduced ? { duration: 0 } : { duration: 1.0, ease: [0.16, 1, 0.3, 1] }}
          />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-[28px] font-normal text-ink leading-none vex-tabular">
            {Math.round(pct * 100)}
            {max === 100 && <span className="text-[0.55em] ml-0.5 text-muted">%</span>}
          </span>
        </div>
      </div>
      {label && <span className="text-[12.5px] text-muted">{label}</span>}
    </div>
  );
};

/* ── MiniScoreRing — compact ring for job/summary cards ──────────────────── */
export const MiniScoreRing = ({ value, size = 48, stroke = 4, tone = 'neutral' }) => {
  const reduced = useIsReducedMotion();
  const pct = Math.max(0, Math.min(1, value / 100));
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference - pct * circumference;
  const strokeColor = RING_TONE[tone] || RING_TONE.neutral;

  return (
    <div className="relative flex-shrink-0" style={{ width: size, height: size }}>
      <svg className="-rotate-90" width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="rgba(255,255,255,0.1)"
          strokeWidth={stroke}
        />
        <Motion.circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke={strokeColor}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circumference}
          initial={reduced ? { strokeDashoffset: offset } : { strokeDashoffset: circumference }}
          animate={{ strokeDashoffset: offset }}
          transition={reduced ? { duration: 0 } : { duration: 0.75, ease: [0.16, 1, 0.3, 1] }}
        />
      </svg>
      <div className="absolute inset-0 flex items-center justify-center">
        <span className="text-[12px] font-medium text-ink leading-none vex-tabular">
          {value}
        </span>
      </div>
    </div>
  );
};

/* ── EmptyState — calm, layered minimal card ─────────────────────────────── */
export const EmptyState = ({ icon: Icon, title, description, action }) => (
  <div className="vex-card-static py-14 px-6 text-center">
    {Icon && (
      <div className="vex-icon-well w-14 h-14 mx-auto rounded-2xl flex items-center justify-center mb-4">
        <Icon className="w-6 h-6 text-muted" strokeWidth={1.6} />
      </div>
    )}
    <p className="text-[15.5px] font-medium text-ink tracking-tight">{title}</p>
    {description && (
      <p className="text-[13px] text-muted mt-1.5 max-w-md mx-auto leading-relaxed">
        {description}
      </p>
    )}
    {action && <div className="mt-5">{action}</div>}
  </div>
);

/* ── Toggle — tactile press-stretch thumb + subtle state ring flash ──────── */
export const Toggle = ({ checked, onChange, disabled = false, ariaLabel }) => {
  const { toggleTransition, prefersReduced } = useVexMotion();

  return (
    <Motion.button
      type="button"
      onClick={() => !disabled && onChange(!checked)}
      role="switch"
      aria-checked={checked}
      aria-label={ariaLabel}
      disabled={disabled}
      whileTap={prefersReduced || disabled ? undefined : { scale: 0.96 }}
      className="vex-toggle relative"
    >
      {/* Subtle monochrome state-change ring flash */}
      {!prefersReduced && (
        <Motion.span
          key={String(checked)}
          aria-hidden="true"
          initial={{ opacity: 0.45, scale: 0.92 }}
          animate={{ opacity: 0, scale: 1.22 }}
          transition={{ duration: 0.36, ease: [0.16, 1, 0.3, 1] }}
          className="pointer-events-none absolute -inset-1 rounded-full border border-white/50"
        />
      )}
      <Motion.span
        layout="position"
        transition={toggleTransition}
        whileTap={prefersReduced || disabled ? undefined : { scaleX: 1.18, scaleY: 0.9 }}
        className="vex-toggle-thumb block"
        style={{ marginLeft: checked ? 'auto' : 0 }}
      />
    </Motion.button>
  );
};

/* ── Modal — backdrop blur fade + subtle scale/blur settle ───────────────── */
export const Modal = ({
  open,
  onClose,
  title,
  kicker,
  description,
  children,
  footer,
  maxWidth = 'max-w-[480px]',
}) => {
  const vexMotion = useVexMotion();

  useEffect(() => {
    if (!open || !onClose) return undefined;
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  return (
    <AnimatePresence>
      {open && (
        <Motion.div
          variants={backdropVariants}
          initial="hidden"
          animate="visible"
          exit="exit"
          onClick={onClose}
          className="vex-modal-backdrop fixed inset-0 z-50 flex items-center justify-center p-4"
        >
          <Motion.div
            variants={vexMotion.modal}
            initial="hidden"
            animate="visible"
            exit="exit"
            role="dialog"
            aria-modal="true"
            aria-label={title}
            onClick={(e) => e.stopPropagation()}
            className={`vex-surface-overlay w-full ${maxWidth} p-6`}
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                {kicker && <span className="kicker">{kicker}</span>}
                {title && (
                  <h2 className="text-[19px] font-medium tracking-tight text-ink mt-1">
                    {title}
                  </h2>
                )}
                {description && (
                  <p className="text-[13px] text-muted mt-1.5 leading-relaxed">
                    {description}
                  </p>
                )}
              </div>
              {onClose && (
                <button
                  type="button"
                  onClick={onClose}
                  aria-label="Close dialog"
                  className="vex-btn-icon"
                >
                  <X className="w-4 h-4" />
                </button>
              )}
            </div>
            {children && <div className="mt-5">{children}</div>}
            {footer && (
              <div className="mt-6 flex items-center justify-end gap-2.5">
                {footer}
              </div>
            )}
          </Motion.div>
        </Motion.div>
      )}
    </AnimatePresence>
  );
};

/* ── Toast — spring entrance with thin animated countdown progress bar ───── */
export const Toast = ({
  open,
  message,
  title,
  variant = 'info',
  durationMs = 3000,
  onDismiss,
}) => {
  const vexMotion = useVexMotion();
  const meta = STATUS_META[variant] || STATUS_META.info;
  const StatusIcon = meta.icon;

  return (
    <AnimatePresence>
      {open && message && (
        <Motion.div
          variants={vexMotion.toast}
          initial="hidden"
          animate="visible"
          exit="exit"
          role={meta.role}
          aria-live={variant === 'error' ? 'assertive' : 'polite'}
          className="vex-toast fixed bottom-5 right-5 z-50 overflow-hidden flex items-center gap-3 px-4 py-3 max-w-[360px]"
          style={{ borderColor: meta.border }}
        >
          <StatusIcon
            className="w-4 h-4 flex-shrink-0"
            strokeWidth={2}
            style={{ color: meta.fg }}
          />
          <div className="min-w-0 flex-1">
            {title && <p className="text-[12.5px] font-medium text-ink">{title}</p>}
            <p className="text-[12.5px] text-ink-soft/90 leading-snug">{message}</p>
          </div>
          {onDismiss && (
            <button
              type="button"
              onClick={onDismiss}
              aria-label="Dismiss notification"
              className="vex-btn-icon -mr-1"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
          {!vexMotion.prefersReduced && durationMs > 0 && (
            <Motion.span
              key={`${variant}-${message}`}
              aria-hidden="true"
              initial={{ scaleX: 1 }}
              animate={{ scaleX: 0 }}
              transition={{ duration: durationMs / 1000, ease: 'linear' }}
              className="pointer-events-none absolute left-0 right-0 bottom-0 h-[1.5px] origin-left opacity-70"
              style={{ background: meta.fg }}
            />
          )}
        </Motion.div>
      )}
    </AnimatePresence>
  );
};

export default {
  Button,
  Card,
  Badge,
  FormField,
  Input,
  Textarea,
  Select,
  SegmentedTabs,
  ErrorBanner,
  PageHeader,
  LoadingState,
  Skeleton,
  StatCard,
  ScoreRing,
  MiniScoreRing,
  EmptyState,
  Toggle,
  Modal,
  Toast,
};

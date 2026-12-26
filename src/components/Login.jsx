import React, { useCallback, useState } from 'react';
import { motion as Motion, AnimatePresence } from 'framer-motion';
import { useNavigate } from 'react-router-dom';
import {
  Mail,
  Lock,
  User,
  ArrowRight,
  Globe,
  ChevronLeft,
  Eye,
  EyeOff,
} from 'lucide-react';
import { Button, ErrorBanner, FormField, Input, SegmentedTabs } from './ui';
import { useVexMotion } from '../lib/motion';
import { useAppState } from '../context/AppStateContext';

/* ----------------------------------------------------------------------------
 * PlacementAI (AIVA) — Cinematic Atmospheric Login
 * Layered dot-grid + pointer-reactive obsidian beam + film grain,
 * settling hairline border-beam card, wordmark mask reveal, morphing pill
 * tabs, magnetic primary submit with specular sheen, elastic blur disclosures.
 * All auth/validation logic preserved identically.
 * ------------------------------------------------------------------------- */

const AUTH_MODES = [
  { value: 'login', label: 'Sign In' },
  { value: 'signup', label: 'Sign Up' },
];

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

const validateAuthForm = ({ isLogin, name, email, password }) => {
  const errors = {};
  const cleanEmail = email.trim();
  const cleanName = name.trim();

  if (!isLogin) {
    if (!cleanName) errors.name = 'Please enter your full name.';
    else if (cleanName.length < 2) errors.name = 'Name must be at least 2 characters.';
  }

  if (!cleanEmail) errors.email = 'Email address is required.';
  else if (!EMAIL_RE.test(cleanEmail)) errors.email = 'Enter a valid email address.';

  if (!password) errors.password = 'Password is required.';
  else if (!isLogin && password.length < 6) {
    errors.password = 'Password must be at least 6 characters.';
  }

  return errors;
};

const Login = () => {
  const navigate = useNavigate();
  const vexMotion = useVexMotion();
  const { user, isAuthenticated, signIn, signUp, signInDemo } = useAppState();

  const [isLogin, setIsLogin] = useState(true);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [name, setName] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [demoLoading, setDemoLoading] = useState(false);
  const [fieldErrors, setFieldErrors] = useState({});
  const [authError, setAuthError] = useState('');

  const handleBackdropPointerMove = useCallback((e) => {
    if (e.pointerType === 'touch') return;
    const rect = e.currentTarget.getBoundingClientRect();
    e.currentTarget.style.setProperty('--px', `${e.clientX - rect.left}px`);
    e.currentTarget.style.setProperty('--py', `${e.clientY - rect.top}px`);
  }, []);

  const handleModeChange = (mode) => {
    setIsLogin(mode === 'login');
    setFieldErrors({});
    setAuthError('');
  };

  const clearFieldError = (field) => {
    if (fieldErrors[field]) {
      setFieldErrors((prev) => ({ ...prev, [field]: undefined }));
    }
    if (authError) setAuthError('');
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (isLoading || demoLoading) return;

    const errors = validateAuthForm({ isLogin, name, email, password });
    setFieldErrors(errors);
    setAuthError('');
    if (Object.keys(errors).length > 0) return;

    setIsLoading(true);
    try {
      if (isLogin) {
        await signIn({ email, password });
      } else {
        await signUp({ name, email, password });
      }
      navigate('/dashboard');
    } catch (err) {
      setAuthError(err?.message || 'Unable to sign in. Please try again.');
    } finally {
      setIsLoading(false);
    }
  };

  const handleDemoSignIn = async () => {
    if (isLoading || demoLoading) return;
    setAuthError('');
    setFieldErrors({});
    setDemoLoading(true);
    try {
      await signInDemo();
      navigate('/dashboard');
    } catch (err) {
      setAuthError(err?.message || 'Unable to start demo session.');
    } finally {
      setDemoLoading(false);
    }
  };

  return (
    <div
      onPointerMove={handleBackdropPointerMove}
      className="min-h-screen relative bg-obsidian-950 flex items-center justify-center px-4 py-12 overflow-hidden"
    >
      {/* Living monochrome depth layers */}
      <div aria-hidden="true" className="vex-login-backdrop absolute inset-0" />
      <div aria-hidden="true" className="vex-dot-grid" />
      <div aria-hidden="true" className="vex-pointer-beam" />
      <div aria-hidden="true" className="vex-login-glow" />
      <div aria-hidden="true" className="vex-film-grain" />

      <div className="absolute top-6 left-6 z-10">
        <button
          type="button"
          onClick={() => navigate('/')}
          className="vex-btn-ghost px-2.5 py-1.5 text-[13px]"
        >
          <ChevronLeft className="w-4 h-4" />
          Back to home
        </button>
      </div>

      <Motion.div
        variants={vexMotion.authCard}
        initial="hidden"
        animate="visible"
        className="w-full max-w-[424px] relative z-10"
      >
        {/* Masked Wordmark Arrival */}
        <div className="flex flex-col items-center mb-8 overflow-hidden">
          <Motion.span
            variants={vexMotion.heroWord}
            initial="hidden"
            animate="visible"
            className="text-[28px] font-semibold tracking-[-0.03em] text-ink inline-block"
          >
            PlacementAI
          </Motion.span>
          <Motion.p
            initial={vexMotion.prefersReduced ? { opacity: 0 } : { opacity: 0, y: 6, filter: 'blur(4px)' }}
            animate={vexMotion.prefersReduced ? { opacity: 1 } : { opacity: 1, y: 0, filter: 'blur(0px)' }}
            transition={{ duration: vexMotion.prefersReduced ? 0.14 : 0.48, delay: 0.12, ease: [0.16, 1, 0.3, 1] }}
            className="text-[13.5px] text-muted mt-1.5"
          >
            From preparation to placement.
          </Motion.p>
        </div>

        {/* Already signed in shortcut */}
        <AnimatePresence>
          {isAuthenticated && user && (
            <Motion.div
              variants={vexMotion.banner}
              initial="hidden"
              animate="visible"
              exit="exit"
              className="mb-4 px-4 py-3 rounded-xl bg-white/[0.04] border border-line-soft flex items-center justify-between gap-3"
            >
              <div className="min-w-0">
                <p className="text-[12.5px] font-medium text-ink truncate">
                  Signed in as {user.name}
                </p>
                <p className="text-[11.5px] text-muted truncate">{user.email}</p>
              </div>
              <Button
                variant="secondary"
                size="sm"
                rightIcon={ArrowRight}
                onClick={() => navigate('/dashboard')}
                className="flex-shrink-0"
              >
                Open
              </Button>
            </Motion.div>
          )}
        </AnimatePresence>

        {/* Liquid glass auth card with settling hairline border-beam */}
        <div className="liquid-glass vex-border-beam rounded-2xl p-7">
          <Motion.div
            variants={vexMotion.staggerContainer(0.055, 0.14)}
            initial="hidden"
            animate="visible"
          >
            {/* Morphing pill tab switcher */}
            <Motion.div variants={vexMotion.staggerItem}>
              <SegmentedTabs
                options={AUTH_MODES}
                value={isLogin ? 'login' : 'signup'}
                onChange={handleModeChange}
                layoutId="auth-mode-pill"
                ariaLabel="Authentication mode"
                className="mb-6"
              />
            </Motion.div>

            <AnimatePresence>
              {authError && (
                <div className="mb-4">
                  <ErrorBanner
                    title={isLogin ? 'Sign in failed' : 'Sign up failed'}
                    message={authError}
                    variant="error"
                    onDismiss={() => setAuthError('')}
                  />
                </div>
              )}
            </AnimatePresence>

            <form onSubmit={handleSubmit} noValidate className="space-y-4">
              <AnimatePresence initial={false} mode="wait">
                {!isLogin && (
                  <Motion.div
                    key="name"
                    variants={vexMotion.collapse}
                    initial="hidden"
                    animate="visible"
                    exit="exit"
                    className="overflow-hidden"
                  >
                    <FormField
                      label="Full Name"
                      htmlFor="auth-full-name"
                      error={fieldErrors.name}
                      className="pb-0.5"
                    >
                      <Input
                        id="auth-full-name"
                        type="text"
                        value={name}
                        onChange={(e) => {
                          setName(e.target.value);
                          clearFieldError('name');
                        }}
                        placeholder="Your full name"
                        autoComplete="name"
                        leftIcon={User}
                        error={Boolean(fieldErrors.name)}
                      />
                    </FormField>
                  </Motion.div>
                )}
              </AnimatePresence>

              <Motion.div variants={vexMotion.staggerItem}>
                <FormField label="Email" htmlFor="auth-email" error={fieldErrors.email}>
                  <Input
                    id="auth-email"
                    type="email"
                    value={email}
                    onChange={(e) => {
                      setEmail(e.target.value);
                      clearFieldError('email');
                    }}
                    placeholder="you@example.com"
                    autoComplete="email"
                    leftIcon={Mail}
                    error={Boolean(fieldErrors.email)}
                  />
                </FormField>
              </Motion.div>

              <Motion.div variants={vexMotion.staggerItem}>
                <FormField
                  label="Password"
                  htmlFor="auth-password"
                  error={fieldErrors.password}
                  helperText={!isLogin && !fieldErrors.password ? 'Minimum 6 characters.' : undefined}
                >
                  <Input
                    id="auth-password"
                    type={showPassword ? 'text' : 'password'}
                    value={password}
                    onChange={(e) => {
                      setPassword(e.target.value);
                      clearFieldError('password');
                    }}
                    placeholder="••••••••"
                    autoComplete={isLogin ? 'current-password' : 'new-password'}
                    leftIcon={Lock}
                    error={Boolean(fieldErrors.password)}
                    rightSlot={
                      <button
                        type="button"
                        onClick={() => setShowPassword((prev) => !prev)}
                        aria-label={showPassword ? 'Hide password' : 'Show password'}
                        className="vex-btn-icon p-1.5"
                      >
                        <AnimatePresence mode="wait" initial={false}>
                          <Motion.span
                            key={showPassword ? 'hide' : 'show'}
                            initial={{ opacity: 0, scale: 0.82 }}
                            animate={{ opacity: 1, scale: 1 }}
                            exit={{ opacity: 0, scale: 0.82 }}
                            transition={{ duration: 0.12 }}
                            className="flex items-center justify-center"
                          >
                            {showPassword ? (
                              <EyeOff className="w-4 h-4" strokeWidth={1.8} />
                            ) : (
                              <Eye className="w-4 h-4" strokeWidth={1.8} />
                            )}
                          </Motion.span>
                        </AnimatePresence>
                      </button>
                    }
                  />
                </FormField>
              </Motion.div>

              <Motion.div variants={vexMotion.staggerItem} className="pt-1">
                <Button
                  type="submit"
                  variant="primary"
                  size="lg"
                  fullWidth
                  magnetic
                  loading={isLoading}
                  disabled={demoLoading}
                  rightIcon={ArrowRight}
                >
                  {isLogin ? 'Sign In' : 'Create Account'}
                </Button>
              </Motion.div>
            </form>

            <Motion.div variants={vexMotion.staggerItem} className="flex items-center gap-3 my-5">
              <div className="flex-1 h-px bg-line-soft" />
              <span className="text-[11px] text-muted-2 font-medium tracking-[0.08em]">
                OR
              </span>
              <div className="flex-1 h-px bg-line-soft" />
            </Motion.div>

            <Motion.div variants={vexMotion.staggerItem}>
              <Button
                type="button"
                variant="secondary"
                fullWidth
                loading={demoLoading}
                disabled={isLoading}
                leftIcon={Globe}
                onClick={handleDemoSignIn}
                className="py-3 text-[14px]"
              >
                Continue as Demo User
              </Button>

              <p className="text-[11.5px] text-muted-2 text-center mt-4 leading-relaxed">
                Accounts are stored locally in this browser until backend auth is enabled.
              </p>
            </Motion.div>
          </Motion.div>
        </div>

        <p className="text-center text-muted text-[13px] mt-6">
          {isLogin ? "Don't have an account? " : 'Already have an account? '}
          <button
            type="button"
            onClick={() => handleModeChange(isLogin ? 'signup' : 'login')}
            className="text-ink hover:text-ink-soft font-medium underline underline-offset-4 decoration-white/25 hover:decoration-white/60 transition-colors cursor-pointer"
          >
            {isLogin ? 'Sign Up' : 'Sign In'}
          </button>
        </p>
      </Motion.div>
    </div>
  );
};

export default Login;

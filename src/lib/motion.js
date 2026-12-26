import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import {
  animate,
  useMotionValue,
  useReducedMotion,
  useSpring,
  useTransform,
} from 'framer-motion';

/* ============================================================================
 * PlacementAI (AIVA) — Signature Cinematic Motion Primitives
 * Restrained easing curves, crisp non-bouncy springs, blur-to-sharp reveals,
 * magnetic & 3D-tilt pointer physics, and unified reduced-motion handling.
 * Honors BOTH OS prefers-reduced-motion AND html[data-reduce-motion="true"].
 * ========================================================================== */

export const VEX_EASE = {
  silk: [0.16, 1, 0.3, 1],
  standard: [0.22, 1, 0.36, 1],
  decelerate: [0.16, 1, 0.3, 1],
  exit: [0.4, 0, 1, 1],
  snappy: [0.2, 0.8, 0.2, 1],
};

export const VEX_DURATION = {
  instant: 0.14,
  fast: 0.2,
  routeIn: 0.24,
  routeOut: 0.13,
  base: 0.34,
  slow: 0.52,
  reveal: 0.58,
};

export const VEX_SPRING = {
  snappy: { type: 'spring', stiffness: 460, damping: 34, mass: 0.7 },
  smooth: { type: 'spring', stiffness: 320, damping: 30, mass: 0.9 },
  indicator: { type: 'spring', stiffness: 400, damping: 34, mass: 0.75 },
  pill: { type: 'spring', stiffness: 360, damping: 32, mass: 0.8 },
  toggle: { type: 'spring', stiffness: 520, damping: 34, mass: 0.65 },
  drawer: { type: 'spring', stiffness: 360, damping: 36, mass: 0.85 },
  magnetic: { type: 'spring', stiffness: 340, damping: 24, mass: 0.55 },
  tilt: { type: 'spring', stiffness: 260, damping: 24, mass: 0.6 },
  toast: { type: 'spring', stiffness: 420, damping: 34, mass: 0.75 },
};

/* ── Reactive DOM reduced-motion observer (Settings -> Reduce motion) ────── */
const subscribeDataReduceMotion = (onChange) => {
  if (typeof document === 'undefined' || typeof MutationObserver === 'undefined') {
    return () => {};
  }
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-reduce-motion'],
  });
  return () => observer.disconnect();
};

const getDataReduceMotion = () =>
  typeof document !== 'undefined' &&
  document.documentElement.dataset.reduceMotion === 'true';

export const useIsReducedMotion = () => {
  const osReduced = useReducedMotion();
  const appReduced = useSyncExternalStore(
    subscribeDataReduceMotion,
    getDataReduceMotion,
    () => false
  );
  return Boolean(osReduced || appReduced);
};

/* ── Page, Route & Section Cinematic Variants ────────────────────────────── */
export const pageVariants = {
  hidden: { opacity: 0, y: 10, filter: 'blur(5px)' },
  visible: {
    opacity: 1,
    y: 0,
    filter: 'blur(0px)',
    transition: { duration: VEX_DURATION.base, ease: VEX_EASE.silk },
  },
  exit: {
    opacity: 0,
    y: -6,
    filter: 'blur(3px)',
    transition: { duration: VEX_DURATION.routeOut, ease: VEX_EASE.exit },
  },
};

export const routeTransitionVariants = {
  hidden: { opacity: 0, y: 8, filter: 'blur(4px)' },
  visible: {
    opacity: 1,
    y: 0,
    filter: 'blur(0px)',
    transition: { duration: VEX_DURATION.routeIn, ease: VEX_EASE.silk },
  },
  exit: {
    opacity: 0,
    y: -4,
    filter: 'blur(3px)',
    transition: { duration: VEX_DURATION.routeOut, ease: VEX_EASE.exit },
  },
};

export const blurRevealVariants = {
  hidden: { opacity: 0, y: 12, scale: 0.99, filter: 'blur(8px)' },
  visible: {
    opacity: 1,
    y: 0,
    scale: 1,
    filter: 'blur(0px)',
    transition: { duration: VEX_DURATION.slow, ease: VEX_EASE.silk },
  },
};

export const heroWordVariants = {
  hidden: {
    opacity: 0,
    y: '36%',
    clipPath: 'inset(0 0 100% 0)',
    filter: 'blur(6px)',
  },
  visible: {
    opacity: 1,
    y: '0%',
    clipPath: 'inset(0 0 0% 0)',
    filter: 'blur(0px)',
    transition: { duration: VEX_DURATION.reveal, ease: VEX_EASE.silk },
  },
};

export const authCardVariants = {
  hidden: { opacity: 0, y: 20, scale: 0.975, filter: 'blur(10px)' },
  visible: {
    opacity: 1,
    y: 0,
    scale: 1,
    filter: 'blur(0px)',
    transition: { duration: VEX_DURATION.reveal, ease: VEX_EASE.silk },
  },
};

export const sectionVariants = {
  hidden: { opacity: 0, y: 12, filter: 'blur(6px)' },
  visible: {
    opacity: 1,
    y: 0,
    filter: 'blur(0px)',
    transition: { duration: VEX_DURATION.base + 0.08, ease: VEX_EASE.silk },
  },
};

/* ── Staggered List / Card / Drawer Reveals ──────────────────────────────── */
export const staggerContainer = (stagger = 0.05, delayChildren = 0.04) => ({
  hidden: { opacity: 0 },
  visible: {
    opacity: 1,
    transition: {
      staggerChildren: stagger,
      delayChildren,
    },
  },
});

export const staggerItem = {
  hidden: { opacity: 0, y: 14, filter: 'blur(5px)' },
  visible: {
    opacity: 1,
    y: 0,
    filter: 'blur(0px)',
    transition: { duration: VEX_DURATION.base + 0.06, ease: VEX_EASE.silk },
  },
};

export const drawerNavContainer = {
  hidden: {},
  visible: {
    transition: { staggerChildren: 0.032, delayChildren: 0.06 },
  },
};

export const drawerNavItem = {
  hidden: { opacity: 0, x: -10 },
  visible: {
    opacity: 1,
    x: 0,
    transition: { duration: 0.24, ease: VEX_EASE.silk },
  },
};

/* ── Disclosures, Overlays, Drawers & Toasts ─────────────────────────────── */
export const collapseVariants = {
  hidden: { opacity: 0, height: 0, filter: 'blur(4px)' },
  visible: {
    opacity: 1,
    height: 'auto',
    filter: 'blur(0px)',
    transition: { duration: 0.28, ease: VEX_EASE.silk },
  },
  exit: {
    opacity: 0,
    height: 0,
    filter: 'blur(4px)',
    transition: { duration: 0.18, ease: VEX_EASE.exit },
  },
};

export const backdropVariants = {
  hidden: { opacity: 0 },
  visible: {
    opacity: 1,
    transition: { duration: 0.2, ease: 'easeOut' },
  },
  exit: {
    opacity: 0,
    transition: { duration: 0.15, ease: 'easeIn' },
  },
};

export const modalVariants = {
  hidden: { opacity: 0, y: 14, scale: 0.955, filter: 'blur(6px)' },
  visible: {
    opacity: 1,
    y: 0,
    scale: 1,
    filter: 'blur(0px)',
    transition: { duration: 0.28, ease: VEX_EASE.silk },
  },
  exit: {
    opacity: 0,
    y: 10,
    scale: 0.97,
    filter: 'blur(4px)',
    transition: { duration: 0.16, ease: VEX_EASE.exit },
  },
};

export const drawerLeftVariants = {
  hidden: { x: '-100%' },
  visible: {
    x: 0,
    transition: VEX_SPRING.drawer,
  },
  exit: {
    x: '-100%',
    transition: { duration: 0.2, ease: VEX_EASE.exit },
  },
};

export const bannerVariants = {
  hidden: { opacity: 0, y: -6, scale: 0.985, filter: 'blur(4px)' },
  visible: {
    opacity: 1,
    y: 0,
    scale: 1,
    filter: 'blur(0px)',
    transition: { duration: 0.24, ease: VEX_EASE.silk },
  },
  exit: {
    opacity: 0,
    y: -4,
    scale: 0.99,
    filter: 'blur(3px)',
    transition: { duration: 0.15, ease: VEX_EASE.exit },
  },
};

export const toastVariants = {
  hidden: { opacity: 0, y: 18, scale: 0.96, filter: 'blur(5px)' },
  visible: {
    opacity: 1,
    y: 0,
    scale: 1,
    filter: 'blur(0px)',
    transition: VEX_SPRING.toast,
  },
  exit: {
    opacity: 0,
    y: 12,
    scale: 0.97,
    filter: 'blur(4px)',
    transition: { duration: 0.16, ease: VEX_EASE.exit },
  },
};

/* ── Micro-Interaction Presets ───────────────────────────────────────────── */
export const buttonTapProps = {
  whileTap: { scale: 0.982 },
  transition: { duration: VEX_DURATION.instant, ease: VEX_EASE.snappy },
};

export const cardHoverLiftProps = {
  whileHover: { y: -2 },
  whileTap: { scale: 0.994 },
  transition: VEX_SPRING.snappy,
};

export const VIEWPORT_ONCE = { once: true, amount: 0.2 };

/* ── Pointer-Driven 3D Card Tilt + Edge Spotlight Hook ───────────────────── */
export const useCardTilt = ({ maxTilt = 4.5, perspective = 960, disabled = false } = {}) => {
  const reduced = useIsReducedMotion();
  const active = !disabled && !reduced;

  const px = useMotionValue(0);
  const py = useMotionValue(0);
  const smoothX = useSpring(px, VEX_SPRING.tilt);
  const smoothY = useSpring(py, VEX_SPRING.tilt);

  const rotateX = useTransform(smoothY, [-0.5, 0.5], [maxTilt, -maxTilt]);
  const rotateY = useTransform(smoothX, [-0.5, 0.5], [-maxTilt, maxTilt]);
  const liftY = useSpring(0, VEX_SPRING.snappy);

  const onPointerMove = useCallback(
    (e) => {
      const rect = e.currentTarget.getBoundingClientRect();
      const localX = e.clientX - rect.left;
      const localY = e.clientY - rect.top;
      e.currentTarget.style.setProperty('--mx', `${localX}px`);
      e.currentTarget.style.setProperty('--my', `${localY}px`);

      if (!active || e.pointerType === 'touch') return;
      const nx = Math.max(-0.5, Math.min(0.5, localX / rect.width - 0.5));
      const ny = Math.max(-0.5, Math.min(0.5, localY / rect.height - 0.5));
      px.set(nx);
      py.set(ny);
      liftY.set(-2);
    },
    [active, px, py, liftY]
  );

  const onPointerLeave = useCallback(() => {
    px.set(0);
    py.set(0);
    liftY.set(0);
  }, [px, py, liftY]);

  if (!active) {
    return { style: undefined, onPointerMove, onPointerLeave };
  }

  return {
    style: {
      transformPerspective: perspective,
      rotateX,
      rotateY,
      y: liftY,
      transformStyle: 'preserve-3d',
    },
    onPointerMove,
    onPointerLeave,
  };
};

/* ── Magnetic Hover Pull Hook ────────────────────────────────────────────── */
export const useMagnetic = ({ strength = 0.2, maxOffset = 6, disabled = false } = {}) => {
  const reduced = useIsReducedMotion();
  const active = !disabled && !reduced;

  const rawX = useMotionValue(0);
  const rawY = useMotionValue(0);
  const x = useSpring(rawX, VEX_SPRING.magnetic);
  const y = useSpring(rawY, VEX_SPRING.magnetic);

  const onPointerMove = useCallback(
    (e) => {
      if (!active || e.pointerType === 'touch') return;
      const rect = e.currentTarget.getBoundingClientRect();
      const dx = (e.clientX - (rect.left + rect.width / 2)) * strength;
      const dy = (e.clientY - (rect.top + rect.height / 2)) * strength;
      rawX.set(Math.max(-maxOffset, Math.min(maxOffset, dx)));
      rawY.set(Math.max(-maxOffset, Math.min(maxOffset, dy)));
    },
    [active, strength, maxOffset, rawX, rawY]
  );

  const onPointerLeave = useCallback(() => {
    rawX.set(0);
    rawY.set(0);
  }, [rawX, rawY]);

  if (!active) {
    return { style: undefined, onPointerMove: undefined, onPointerLeave: undefined };
  }

  return { style: { x, y }, onPointerMove, onPointerLeave };
};

/* ── Smooth Numeric Count-Up (instant under reduced motion) ──────────────── */
export const useCountUp = (target, { duration = 0.7, decimals = 0, instant = false } = {}) => {
  const reduced = useIsReducedMotion();
  const skipAnimation = instant || reduced;
  const safeTarget = Number.isFinite(Number(target)) ? Number(target) : 0;
  const motionValue = useMotionValue(skipAnimation ? safeTarget : 0);
  const [display, setDisplay] = useState(
    skipAnimation ? safeTarget.toFixed(decimals) : (0).toFixed(decimals)
  );

  useEffect(() => {
    if (skipAnimation) {
      motionValue.set(safeTarget);
      return undefined;
    }

    const controls = animate(motionValue, safeTarget, {
      duration,
      ease: VEX_EASE.silk,
      onUpdate: (latest) => {
        const value = decimals > 0 ? latest.toFixed(decimals) : Math.round(latest).toString();
        setDisplay(value);
      },
    });

    return () => controls.stop();
  }, [safeTarget, duration, decimals, skipAnimation, motionValue]);

  return skipAnimation ? safeTarget.toFixed(decimals) : display;
};

/* ── Reduced-Motion-Safe Hook ────────────────────────────────────────────── */
export const useVexMotion = () => {
  const prefersReduced = useIsReducedMotion();

  if (prefersReduced) {
    const fadeOnly = {
      hidden: { opacity: 0 },
      visible: { opacity: 1, transition: { duration: VEX_DURATION.instant } },
      exit: { opacity: 0, transition: { duration: VEX_DURATION.instant } },
    };

    return {
      prefersReduced: true,
      page: fadeOnly,
      route: fadeOnly,
      blurReveal: fadeOnly,
      heroWord: fadeOnly,
      authCard: fadeOnly,
      section: fadeOnly,
      modal: fadeOnly,
      banner: fadeOnly,
      toast: fadeOnly,
      collapse: fadeOnly,
      drawerNavContainer: { hidden: {}, visible: {} },
      drawerNavItem: fadeOnly,
      staggerContainer: () => ({
        hidden: { opacity: 0 },
        visible: { opacity: 1, transition: { duration: VEX_DURATION.instant } },
      }),
      staggerItem: fadeOnly,
      indicatorTransition: { duration: 0 },
      pillTransition: { duration: 0 },
      toggleTransition: { duration: 0 },
      drawerTransition: { duration: 0 },
      cardInteractive: {},
      buttonTap: {},
    };
  }

  return {
    prefersReduced: false,
    page: pageVariants,
    route: routeTransitionVariants,
    blurReveal: blurRevealVariants,
    heroWord: heroWordVariants,
    authCard: authCardVariants,
    section: sectionVariants,
    modal: modalVariants,
    banner: bannerVariants,
    toast: toastVariants,
    collapse: collapseVariants,
    drawerNavContainer,
    drawerNavItem,
    staggerContainer,
    staggerItem,
    indicatorTransition: VEX_SPRING.indicator,
    pillTransition: VEX_SPRING.pill,
    toggleTransition: VEX_SPRING.toggle,
    drawerTransition: VEX_SPRING.drawer,
    cardInteractive: cardHoverLiftProps,
    buttonTap: buttonTapProps,
  };
};

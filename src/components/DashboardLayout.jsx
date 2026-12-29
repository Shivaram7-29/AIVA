import React, { useState } from 'react';
import { NavLink, useLocation, useNavigate, useOutlet } from 'react-router-dom';
import { motion as Motion, AnimatePresence } from 'framer-motion';
import {
  LayoutDashboard,
  BookOpen,
  Code,
  Mic,
  Settings,
  LogOut,
  Menu,
  X,
  Bot,
  Briefcase,
} from 'lucide-react';
import {
  backdropVariants,
  drawerLeftVariants,
  useVexMotion,
} from '../lib/motion';
import { useAppState } from '../context/AppStateContext';

/* ----------------------------------------------------------------------------
 * PlacementAI (AIVA) — Fluid VEX Application Shell
 * Gliding dual-layer layoutId sidebar indicator (accent beam + glass pill),
 * snappy AnimatePresence mode="wait" route micro-blur transitions using
 * frozen useOutlet(), and spring-driven mobile drawer with staggered links.
 * ------------------------------------------------------------------------- */

const sidebarLinks = [
  { to: '/dashboard', icon: LayoutDashboard, label: 'Dashboard', end: true },
  { to: '/dashboard/job-agent', icon: Bot, label: 'Job Search' },
  { to: '/dashboard/applications', icon: Briefcase, label: 'Applications' },
  { to: '/dashboard/aptitude', icon: BookOpen, label: 'Aptitude Test' },
  { to: '/dashboard/coding', icon: Code, label: 'Coding Round' },
  { to: '/dashboard/interview', icon: Mic, label: 'AI Interview' },
  { to: '/dashboard/settings', icon: Settings, label: 'Settings' },
];

const ROUTE_TITLES = {
  '/dashboard': { title: 'Overview', subtitle: 'Your AI-powered placement workspace' },
  '/dashboard/job-agent': { title: 'Job Search', subtitle: 'Resume analysis, job ranking & Smart Apply' },
  '/dashboard/coding-preparations': { title: 'My Coding Preparations', subtitle: 'Saved job-specific coding workspaces' },
  '/dashboard/job-coding-prep': { title: 'Job Coding Prep', subtitle: 'Role-tailored coding practice & progress' },
  '/dashboard/applications': { title: 'Applications', subtitle: 'Pipeline status and follow-ups' },
  '/dashboard/aptitude': { title: 'Aptitude Test', subtitle: 'TCS NQT-style placement assessment' },
  '/dashboard/coding': { title: 'Coding Round', subtitle: 'Timed programming workspace' },
  '/dashboard/interview': { title: 'AI Interview', subtitle: 'Interactive mock interview room' },
  '/dashboard/settings': { title: 'Settings', subtitle: 'Profile, appearance & AI defaults' },
};

const SidebarNav = ({
  railLayoutId,
  pillLayoutId,
  indicatorTransition,
  pillTransition,
  onNavigate,
  animatedItems = false,
  drawerNavItem,
}) => (
  <>
    {sidebarLinks.map((link) => {
      const Icon = link.icon;
      const item = (
        <NavLink
          key={link.to}
          to={link.to}
          end={link.end}
          onClick={onNavigate}
          className={({ isActive }) =>
            `vex-nav-item ${isActive ? 'vex-nav-item-active' : ''}`
          }
        >
          {({ isActive }) => (
            <>
              {isActive && (
                <Motion.span
                  layoutId={railLayoutId}
                  aria-hidden="true"
                  className="vex-nav-rail"
                  transition={indicatorTransition}
                />
              )}
              {isActive && (
                <Motion.span
                  layoutId={pillLayoutId}
                  aria-hidden="true"
                  className="vex-nav-pill"
                  transition={pillTransition}
                />
              )}
              <Icon
                className={`relative z-10 w-[18px] h-[18px] flex-shrink-0 transition-colors ${
                  isActive ? 'text-ink' : 'text-muted-2'
                }`}
                strokeWidth={isActive ? 2 : 1.6}
              />
              <span className="relative z-10">{link.label}</span>
            </>
          )}
        </NavLink>
      );

      if (animatedItems) {
        return (
          <Motion.div key={link.to} variants={drawerNavItem}>
            {item}
          </Motion.div>
        );
      }

      return item;
    })}
  </>
);

const DashboardLayout = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const outlet = useOutlet();
  const vexMotion = useVexMotion();
  const { displayUser, isAuthenticated, signOut } = useAppState();
  const [sidebarOpen, setSidebarOpen] = useState(false);

  const routeMeta = ROUTE_TITLES[location.pathname] || {
    title: 'Welcome back.',
    subtitle: 'Your AI-powered placement workspace',
  };

  const handleLogout = () => {
    signOut();
    navigate('/login');
  };

  return (
    <div className="vex-surface-canvas min-h-screen flex relative">
      {/* Subtle static ambient sheen behind content (zero perf impact on R3F) */}
      <div
        aria-hidden="true"
        className="vex-ambient-backdrop fixed inset-0 z-0"
      />

      {/* Desktop Sticky Sidebar */}
      <aside className="hidden lg:flex vex-sidebar sticky top-0 left-0 z-40 h-screen flex-col flex-shrink-0">
        <div className="vex-sidebar-brand flex items-center gap-2 px-5 border-b vex-divider">
          <span className="text-[19px] font-semibold tracking-[-0.025em] text-ink">
            AIVA
          </span>
        </div>

        <nav
          aria-label="Workspace navigation"
          className="flex-1 px-3 py-4 space-y-0.5 overflow-y-auto dark-scroll"
        >
          <p className="kicker text-[10px] px-3 mb-2.5 mt-1">
            Workspace
          </p>
          <SidebarNav
            railLayoutId="nav-active"
            pillLayoutId="nav-active-pill"
            indicatorTransition={vexMotion.indicatorTransition}
            pillTransition={vexMotion.pillTransition}
          />
        </nav>

        <div className="px-3 py-4 border-t vex-divider">
          <button
            type="button"
            onClick={handleLogout}
            className="vex-nav-item w-full cursor-pointer bg-transparent"
          >
            <LogOut className="relative z-10 w-[18px] h-[18px] text-muted-2" strokeWidth={1.6} />
            <span className="relative z-10">{isAuthenticated ? 'Sign Out' : 'Sign In'}</span>
          </button>
        </div>
      </aside>

      {/* Mobile Spring Drawer + Backdrop Blur */}
      <AnimatePresence>
        {sidebarOpen && (
          <>
            <Motion.div
              key="mobile-backdrop"
              variants={backdropVariants}
              initial="hidden"
              animate="visible"
              exit="exit"
              className="vex-modal-backdrop fixed inset-0 z-40 lg:hidden"
              onClick={() => setSidebarOpen(false)}
            />
            <Motion.aside
              key="mobile-drawer"
              variants={drawerLeftVariants}
              initial="hidden"
              animate="visible"
              exit="exit"
              transition={vexMotion.drawerTransition}
              className="lg:hidden vex-sidebar fixed top-0 left-0 z-50 h-screen flex flex-col"
            >
              <div className="vex-sidebar-brand flex items-center gap-2 px-5 border-b vex-divider">
                <span className="text-[19px] font-semibold tracking-[-0.025em] text-ink">
                  AIVA
                </span>
                <button
                  type="button"
                  aria-label="Close navigation menu"
                  onClick={() => setSidebarOpen(false)}
                  className="vex-btn-icon ml-auto"
                >
                  <X className="w-5 h-5" />
                </button>
              </div>

              <Motion.nav
                aria-label="Mobile workspace navigation"
                variants={vexMotion.drawerNavContainer}
                initial="hidden"
                animate="visible"
                className="flex-1 px-3 py-4 space-y-0.5 overflow-y-auto dark-scroll"
              >
                <p className="kicker text-[10px] px-3 mb-2.5 mt-1">
                  Workspace
                </p>
                <SidebarNav
                  railLayoutId="nav-active-mobile"
                  pillLayoutId="nav-active-pill-mobile"
                  indicatorTransition={vexMotion.indicatorTransition}
                  pillTransition={vexMotion.pillTransition}
                  onNavigate={() => setSidebarOpen(false)}
                  animatedItems
                  drawerNavItem={vexMotion.drawerNavItem}
                />
              </Motion.nav>

              <div className="px-3 py-4 border-t vex-divider">
                <button
                  type="button"
                  onClick={() => {
                    setSidebarOpen(false);
                    handleLogout();
                  }}
                  className="vex-nav-item w-full cursor-pointer bg-transparent"
                >
                  <LogOut className="relative z-10 w-[18px] h-[18px] text-muted-2" strokeWidth={1.6} />
                  <span className="relative z-10">{isAuthenticated ? 'Sign Out' : 'Sign In'}</span>
                </button>
              </div>
            </Motion.aside>
          </>
        )}
      </AnimatePresence>

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-h-screen min-w-0 relative z-10">
        {/* Top Bar */}
        <header className="vex-topbar sticky top-0 z-30 px-6 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3.5 min-w-0">
            <button
              type="button"
              aria-label="Open navigation menu"
              onClick={() => setSidebarOpen(true)}
              className="vex-btn-icon lg:hidden text-ink"
            >
              <Menu className="w-5 h-5" />
            </button>
            <AnimatePresence mode="wait" initial={false}>
              <Motion.div
                key={location.pathname}
                initial={vexMotion.prefersReduced ? { opacity: 0 } : { opacity: 0, y: 4 }}
                animate={vexMotion.prefersReduced ? { opacity: 1 } : { opacity: 1, y: 0 }}
                exit={vexMotion.prefersReduced ? { opacity: 0 } : { opacity: 0, y: -3 }}
                transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
                className="min-w-0"
              >
                <h2 className="text-[14px] font-medium text-ink leading-tight truncate">
                  {routeMeta.title}
                </h2>
                <p className="text-[12px] text-muted truncate">
                  {routeMeta.subtitle}
                </p>
              </Motion.div>
            </AnimatePresence>
          </div>

          <button
            type="button"
            onClick={() => navigate('/dashboard/settings')}
            aria-label="Open profile settings"
            className="flex items-center gap-3 flex-shrink-0 rounded-xl px-2 py-1 hover:bg-white/[0.045] transition-colors cursor-pointer"
          >
            <div className="text-right hidden sm:block">
              <p className="text-[12.5px] font-medium text-ink leading-tight">
                {displayUser.name}
              </p>
              <p className="text-[11.5px] text-muted">
                {displayUser.email}
              </p>
            </div>
            <div className="vex-icon-well w-9 h-9 rounded-full flex items-center justify-center text-ink font-medium text-[12px]">
              {displayUser.initials}
            </div>
          </button>
        </header>

        {/* Page Content — Snappy Micro-Blur Route Crossfade (< 0.3s) */}
        <main className="vex-main-content flex-1 overflow-y-auto">
          <AnimatePresence mode="wait" initial={false}>
            <Motion.div
              key={location.pathname}
              variants={vexMotion.route}
              initial="hidden"
              animate="visible"
              exit="exit"
            >
              {outlet}
            </Motion.div>
          </AnimatePresence>
        </main>
      </div>
    </div>
  );
};

export default DashboardLayout;

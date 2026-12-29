import { lazy, Suspense } from 'react';
import { BrowserRouter as Router, Routes, Route } from 'react-router-dom';
import { motion as Motion, MotionConfig } from 'framer-motion';
import { ArrowRight } from 'lucide-react';
import { sectionVariants } from './lib/motion';

import LandingPage from './components/LandingPage';
import Login from './components/Login';
import DashboardLayout from './components/DashboardLayout';
import Dashboard from './components/Dashboard';

import AptitudeTest from './components/AptitudeTest';
import AIInterview from './components/AIInterview';
import JobSearchAgent from './components/JobSearchAgent';
import ApplicationTracker from './components/ApplicationTracker';
import Settings from './components/Settings';
import { LoadingState } from './components/ui';
import { AppStateProvider, useAppState } from './context/AppStateContext';

const CodingRound = lazy(() => import('./components/coding/CodingRound'));
const JobCodingPrep = lazy(() => import('./components/coding/JobCodingPrep'));
const MyCodingPreparations = lazy(() => import('./components/coding/MyCodingPreparations'));

function AppRoutes() {
  const { settings } = useAppState();
  const reduceMotion = settings?.appearance?.reduceMotion ? 'always' : 'user';

  return (
    <MotionConfig reducedMotion={reduceMotion}>
      <Router>
        <Routes>
          {/* Public Routes */}
          <Route path="/" element={<LandingPage />} />
          <Route path="/login" element={<Login />} />

          {/* Dashboard Routes (nested under DashboardLayout) */}
          <Route path="/dashboard" element={<DashboardLayout />}>
            <Route index element={<Dashboard />} />

            <Route path="job-agent" element={<JobSearchAgent />} />
            <Route path="applications" element={<ApplicationTracker />} />
            <Route path="aptitude" element={<AptitudeTest />} />
            <Route
              path="coding"
              element={
                <Suspense fallback={<LoadingState message="Loading coding workspace…" />}>
                  <CodingRound />
                </Suspense>
              }
            />
            <Route
              path="job-coding-prep"
              element={
                <Suspense fallback={<LoadingState message="Loading job coding prep…" />}>
                  <JobCodingPrep />
                </Suspense>
              }
            />
            <Route
              path="coding-preparations"
              element={
                <Suspense fallback={<LoadingState message="Loading coding preparations…" />}>
                  <MyCodingPreparations />
                </Suspense>
              }
            />
            <Route path="interview" element={<AIInterview />} />
            <Route path="reports" element={<ComingSoon title="Reports" />} />
            <Route path="settings" element={<Settings />} />
          </Route>
        </Routes>
      </Router>
    </MotionConfig>
  );
}

function App() {
  return (
    <AppStateProvider>
      <AppRoutes />
    </AppStateProvider>
  );
}

/* ── VEX-style "Coming Soon" placeholder ────────────────────────────────── */
function ComingSoon({ title }) {
  return (
    <div className="max-w-[760px] mx-auto flex flex-col items-center justify-center min-h-[60vh] text-center animate-page-enter">
      <Motion.div
        variants={sectionVariants}
        initial="hidden"
        animate="visible"
        className="liquid-glass w-16 h-16 rounded-2xl flex items-center justify-center mb-6"
      >
        <span className="text-[28px] font-light text-ink">{title.charAt(0)}</span>
      </Motion.div>
      <span className="kicker">Coming soon</span>
      <h2 className="vex-page-title mt-2">{title}</h2>
      <p className="text-[14px] text-muted mt-3 max-w-md leading-relaxed">
        Something useful is being built. We're crafting this module with the
        same care as the rest of AIVA — check back soon.
      </p>
      <div className="mt-6 inline-flex items-center gap-1.5 text-[13px] text-muted-2">
        <span>In the meantime, explore</span>
        <span className="text-ink font-medium">Job Search</span>
        <ArrowRight className="w-3.5 h-3.5 text-ink" strokeWidth={1.5} />
      </div>
    </div>
  );
}

export default App;

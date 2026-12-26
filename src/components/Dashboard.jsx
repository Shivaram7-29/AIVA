import React, { useEffect, useMemo, useState } from 'react';
import { motion as Motion } from 'framer-motion';
import { useNavigate } from 'react-router-dom';
import {
  FileSearch,
  Bot,
  Send,
  Briefcase,
  BookOpen,
  Mic,
  Code2,
  ArrowRight,
  Clock,
  CheckCircle2,
  Layers,
  Activity,
} from 'lucide-react';
import { Badge, Button, EmptyState, StatCard } from './ui';
import { useCardTilt, useCountUp, useVexMotion } from '../lib/motion';
import { fetchApplicationsSummary } from '../lib/api';
import { readLocalDashboardSnapshot } from '../lib/session';
import { useAppState } from '../context/AppStateContext';

/* ----------------------------------------------------------------------------
 * PlacementAI (AIVA) — Signature Living Command Center Dashboard
 * Masked word-by-word hero reveal, mechanical blur-roll stat counters with
 * sweeping bottom hairlines, 3D-tilt edge-spotlight cards for all 7 modules,
 * and subtle breathing live-status rings.
 * ------------------------------------------------------------------------- */

const APP_STATUS_BADGE = {
  Offer: 'success',
  Interview: 'info',
  Submitted: 'info',
  Applied: 'neutral',
  Assessment: 'warning',
  'Submitted - Verification Required': 'warning',
  Applying: 'neutral',
  Saved: 'neutral',
  Failed: 'error',
  Rejected: 'error',
};

const getFirstName = (fullName) => {
  const clean = String(fullName || '').trim();
  if (!clean) return 'there';
  return clean.split(/\s+/)[0];
};

const AnimatedStatCard = ({ label, count, sublabel, icon, badge, instant, live }) => {
  const animatedValue = useCountUp(count, { duration: 0.72, instant });
  return (
    <StatCard
      label={label}
      value={
        <Motion.span
          initial={instant ? undefined : { opacity: 0.25, filter: 'blur(5px)' }}
          animate={instant ? undefined : { opacity: 1, filter: 'blur(0px)' }}
          transition={{ duration: 0.42, ease: [0.16, 1, 0.3, 1] }}
          className="inline-block"
        >
          {animatedValue}
        </Motion.span>
      }
      sublabel={sublabel}
      icon={icon}
      badge={badge}
      live={live}
    />
  );
};

const ModuleCard = ({ mod, onNavigate, variants, className = '' }) => {
  const tilt = useCardTilt({ maxTilt: 4.5, perspective: 960 });
  const Icon = mod.icon;

  return (
    <Motion.div variants={variants} className={className}>
      <Motion.button
        type="button"
        onClick={() => onNavigate(mod.link)}
        style={tilt.style}
        onPointerMove={tilt.onPointerMove}
        onPointerLeave={tilt.onPointerLeave}
        className="group w-full h-full text-left vex-edge-card vex-spotlight-card p-6 cursor-pointer will-change-transform"
      >
        <div className="relative z-10 flex items-start gap-4">
          <div className="vex-icon-well w-10 h-10 rounded-xl flex items-center justify-center flex-shrink-0 transition-all duration-300 group-hover:scale-[1.04] group-hover:bg-white/[0.09] group-hover:border-white/25 group-hover:shadow-[0_0_0_4px_rgba(255,255,255,0.045)]">
            <Icon
              className="w-5 h-5 text-ink-soft/85 group-hover:text-ink transition-colors"
              strokeWidth={1.6}
            />
          </div>
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2.5 flex-wrap">
              <h3 className="vex-card-title">{mod.title}</h3>
              <Badge
                variant={mod.badge.variant}
                dot={mod.badge.variant !== 'neutral'}
                pulse={Boolean(mod.badge.pulse)}
              >
                {mod.badge.label}
              </Badge>
            </div>
            <p className="vex-body-muted mt-1.5 max-w-[68ch]">
              {mod.description}
            </p>
          </div>
          <ArrowRight
            className="w-4 h-4 text-muted-2 group-hover:text-ink group-hover:translate-x-1 transition-all duration-200 flex-shrink-0 mt-1"
            strokeWidth={1.6}
          />
        </div>
      </Motion.button>
    </Motion.div>
  );
};

const Dashboard = () => {
  const navigate = useNavigate();
  const vexMotion = useVexMotion();
  const { displayUser, settings } = useAppState();
  const instantCount = Boolean(settings?.appearance?.reduceMotion || vexMotion.prefersReduced);

  const [localSnapshot] = useState(() => readLocalDashboardSnapshot());
  const [appsState, setAppsState] = useState({
    loading: true,
    online: true,
    applications: [],
    total: 0,
  });

  useEffect(() => {
    const controller = new AbortController();
    fetchApplicationsSummary({ signal: controller.signal }).then((result) => {
      if (controller.signal.aborted) return;
      setAppsState({
        loading: false,
        online: !result.offline,
        applications: result.applications,
        total: result.total,
      });
    });
    return () => controller.abort();
  }, []);

  const hour = new Date().getHours();
  const greeting =
    hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
  const firstName = getFirstName(displayUser.name);
  const heroWords = useMemo(
    () => `${greeting}, ${firstName}.`.split(' '),
    [greeting, firstName]
  );

  const interviewsAndOffers = useMemo(
    () =>
      appsState.applications.filter(
        (app) => app?.status === 'Interview' || app?.status === 'Offer'
      ).length,
    [appsState.applications]
  );

  const recentApps = useMemo(
    () => appsState.applications.slice(0, 4),
    [appsState.applications]
  );

  const modules = useMemo(
    () => [
      {
        title: 'Resume Analyzer',
        description:
          'Parse skills, education, projects, and target roles from your PDF resume into a structured profile.',
        icon: FileSearch,
        link: '/dashboard/job-agent',
        badge: localSnapshot.hasResumeProfile
          ? {
              label: `${localSnapshot.resumeSkillsCount} skills indexed`,
              variant: 'success',
            }
          : { label: 'Ready to scan', variant: 'neutral' },
      },
      {
        title: 'Job Search Agent',
        description:
          'Search live job listings and rank every role by AI match score against your parsed resume.',
        icon: Bot,
        link: '/dashboard/job-agent',
        badge: { label: 'AI Ranked', variant: 'info' },
      },
      {
        title: 'Smart Application Agent',
        description:
          'Generate tailored cover letters, prep answers, and launch assisted applications in one flow.',
        icon: Send,
        link: '/dashboard/job-agent',
        badge: settings.ai.autoGenerateAnswers
          ? { label: 'Auto-answers on', variant: 'success' }
          : { label: 'Review mode', variant: 'neutral' },
      },
      {
        title: 'Application Tracker',
        description:
          'Monitor saved, applied, assessment, interview, and offer stages in a unified placement pipeline.',
        icon: Briefcase,
        link: '/dashboard/applications',
        badge: appsState.online
          ? {
              label: `${appsState.total} tracked`,
              variant: appsState.total > 0 ? 'success' : 'neutral',
              pulse: appsState.total > 0,
            }
          : { label: 'Backend offline', variant: 'warning' },
      },
      {
        title: 'Aptitude Test',
        description:
          'Practice a timed TCS NQT-style placement test covering numerical, logical, and verbal ability.',
        icon: BookOpen,
        link: '/dashboard/aptitude',
        badge: localSnapshot.hasActiveAptitude
          ? { label: 'In progress', variant: 'warning', pulse: true }
          : { label: '60 MCQs', variant: 'neutral' },
      },
      {
        title: 'AI Interviewer',
        description:
          'Rehearse with an interactive AI interviewer that asks follow-ups and scores every answer.',
        icon: Mic,
        link: '/dashboard/interview',
        badge: settings.ai.voiceEnabled
          ? { label: 'Voice enabled', variant: 'info', pulse: true }
          : { label: 'Text mode', variant: 'neutral' },
      },
      {
        title: 'Coding Assessment',
        description:
          'Solve timed algorithmic problems with an in-browser editor, sandbox execution, and hints.',
        icon: Code2,
        link: '/dashboard/coding',
        badge: localSnapshot.hasActiveCoding
          ? { label: 'In progress', variant: 'warning', pulse: true }
          : { label: '4 Languages', variant: 'neutral' },
      },
    ],
    [
      appsState.online,
      appsState.total,
      localSnapshot.hasActiveAptitude,
      localSnapshot.hasActiveCoding,
      localSnapshot.hasResumeProfile,
      localSnapshot.resumeSkillsCount,
      settings.ai.autoGenerateAnswers,
      settings.ai.voiceEnabled,
    ]
  );

  return (
    <div className="max-w-[1120px] mx-auto space-y-10">
      {/* Greeting Hero — Masked Word Reveal */}
      <div>
        <Motion.span
          variants={vexMotion.blurReveal}
          initial="hidden"
          animate="visible"
          className="kicker"
        >
          PlacementAI
        </Motion.span>
        <Motion.h1
          variants={vexMotion.staggerContainer(0.055, 0.04)}
          initial="hidden"
          animate="visible"
          aria-label={`${greeting}, ${firstName}.`}
          className="vex-display mt-2 flex flex-wrap gap-x-[0.26em]"
        >
          {heroWords.map((word, idx) => (
            <Motion.span
              key={`${word}-${idx}`}
              variants={vexMotion.heroWord}
              className="inline-block will-change-transform"
              aria-hidden="true"
            >
              {word}
            </Motion.span>
          ))}
        </Motion.h1>
        <Motion.p
          variants={vexMotion.blurReveal}
          initial="hidden"
          animate="visible"
          transition={{ delay: 0.14 }}
          className="text-[15px] text-muted mt-2 max-w-[580px]"
        >
          All seven modules of your placement workspace, ready when you are.
        </Motion.p>
      </div>

      {/* Live Animated Stat Cards */}
      <Motion.div
        variants={vexMotion.staggerContainer(0.05, 0.08)}
        initial="hidden"
        animate="visible"
        className="grid grid-cols-2 lg:grid-cols-4 gap-3.5"
      >
        <Motion.div variants={vexMotion.staggerItem}>
          <AnimatedStatCard
            label="Applications Tracked"
            count={appsState.total}
            sublabel={
              appsState.loading
                ? 'Syncing pipeline…'
                : appsState.online
                  ? 'Live from FastAPI'
                  : 'Start backend to sync'
            }
            icon={Briefcase}
            instant={instantCount}
            live={!appsState.loading && appsState.online}
            badge={
              !appsState.loading && !appsState.online ? (
                <Badge variant="warning">Offline</Badge>
              ) : null
            }
          />
        </Motion.div>

        <Motion.div variants={vexMotion.staggerItem}>
          <AnimatedStatCard
            label="Interviews & Offers"
            count={interviewsAndOffers}
            sublabel="Active advanced stages"
            icon={CheckCircle2}
            instant={instantCount}
          />
        </Motion.div>

        <Motion.div variants={vexMotion.staggerItem}>
          <AnimatedStatCard
            label="Resume Skills"
            count={localSnapshot.resumeSkillsCount}
            sublabel={
              localSnapshot.hasResumeProfile
                ? `${localSnapshot.targetRolesCount} target roles`
                : 'Upload resume in Job Search'
            }
            icon={Layers}
            instant={instantCount}
          />
        </Motion.div>

        <Motion.div variants={vexMotion.staggerItem}>
          <AnimatedStatCard
            label="Active Assessments"
            count={localSnapshot.activeAssessmentsCount}
            sublabel={
              localSnapshot.activeAssessmentsCount > 0
                ? 'Resume unfinished attempts'
                : 'Aptitude & Coding idle'
            }
            icon={Activity}
            instant={instantCount}
            live={localSnapshot.activeAssessmentsCount > 0}
          />
        </Motion.div>
      </Motion.div>

      {/* All 7 Core AIVA Modules — 3D Tilt + Border Glow Cards */}
      <section aria-labelledby="modules-heading">
        <div className="flex items-center justify-between mb-4">
          <h2 id="modules-heading" className="vex-section-title">
            Your workspace modules
          </h2>
          <Badge variant="neutral">7 Modules</Badge>
        </div>

        <Motion.div
          variants={vexMotion.staggerContainer(0.048, 0.12)}
          initial="hidden"
          animate="visible"
          className="grid grid-cols-1 md:grid-cols-2 gap-3.5"
        >
          {modules.map((mod, idx) => (
            <ModuleCard
              key={mod.title}
              mod={mod}
              onNavigate={navigate}
              variants={vexMotion.staggerItem}
              className={idx === modules.length - 1 ? 'md:col-span-2' : ''}
            />
          ))}
        </Motion.div>
      </section>

      {/* Recent Activity — Live Applications or Calm Empty State */}
      <section aria-labelledby="activity-heading">
        <div className="flex items-center justify-between mb-4">
          <h2 id="activity-heading" className="vex-section-title">
            Recent activity
          </h2>
          {recentApps.length > 0 ? (
            <button
              type="button"
              onClick={() => navigate('/dashboard/applications')}
              className="text-[12.5px] font-medium text-muted hover:text-ink inline-flex items-center gap-1 transition-colors cursor-pointer"
            >
              View all
              <ArrowRight className="w-3.5 h-3.5" strokeWidth={1.6} />
            </button>
          ) : (
            <Clock className="w-4 h-4 text-muted-2" strokeWidth={1.6} />
          )}
        </div>

        {recentApps.length > 0 ? (
          <div className="vex-card-solid overflow-hidden divide-y divide-line-faint">
            {recentApps.map((app) => (
              <button
                key={app.app_id}
                type="button"
                onClick={() => navigate('/dashboard/applications')}
                className="w-full text-left flex items-center justify-between gap-4 px-5 py-3.5 hover:bg-white/[0.03] transition-colors cursor-pointer"
              >
                <div className="min-w-0">
                  <p className="text-[14px] font-medium text-ink truncate">
                    {app.job_title || app.title || 'Saved Role'}
                  </p>
                  <p className="text-[12.5px] text-muted truncate mt-0.5">
                    {app.company || 'Company'}
                    {app.location ? ` · ${app.location}` : ''}
                  </p>
                </div>
                <Badge variant={APP_STATUS_BADGE[app.status] || 'neutral'} dot>
                  {app.status || 'Saved'}
                </Badge>
              </button>
            ))}
          </div>
        ) : (
          <EmptyState
            icon={Clock}
            title={
              appsState.loading
                ? 'Checking recent applications…'
                : appsState.online
                  ? 'No recent activity yet'
                  : 'Activity sync paused'
            }
            description={
              appsState.online
                ? 'Track a job or complete a practice session to see updates here.'
                : 'FastAPI is currently unreachable. Start the backend server to pull live applications.'
            }
            action={
              <Button
                variant="secondary"
                size="sm"
                rightIcon={ArrowRight}
                onClick={() => navigate('/dashboard/job-agent')}
              >
                Launch Job Search
              </Button>
            }
          />
        )}
      </section>

      {/* Recommended next step — single premium CTA */}
      <Motion.div
        variants={vexMotion.blurReveal}
        initial="hidden"
        animate="visible"
        className="liquid-glass rounded-2xl p-7 md:p-8"
      >
        <div className="flex flex-col md:flex-row items-start md:items-center justify-between gap-5">
          <div className="flex-1">
            <span className="kicker">Recommended</span>
            <h3 className="text-[22px] md:text-[26px] font-normal tracking-[-0.02em] text-ink mt-2 leading-snug">
              Start with the AI Job Search Agent.
            </h3>
            <p className="text-[14px] text-ink-soft/75 mt-2 max-w-[520px] leading-relaxed">
              Upload your resume, let AI find matching jobs, and apply with
              AI-prepared applications. Default search region:{' '}
              <span className="text-ink font-medium">
                {settings.preferences.defaultLocation}
              </span>
              .
            </p>
          </div>
          <Button
            variant="primary"
            magnetic
            rightIcon={ArrowRight}
            onClick={() => navigate('/dashboard/job-agent')}
            className="flex-shrink-0"
          >
            Start now
          </Button>
        </div>
      </Motion.div>
    </div>
  );
};

export default Dashboard;

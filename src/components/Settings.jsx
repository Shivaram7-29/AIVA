import React, { useEffect, useMemo, useState } from 'react';
import { motion as Motion, AnimatePresence } from 'framer-motion';
import { useNavigate } from 'react-router-dom';
import {
  User,
  Bell,
  SlidersHorizontal,
  Bot,
  Globe,
  Moon,
  Mail,
  MapPin,
  Save,
  Volume2,
  Clock,
  RotateCcw,
  Info,
  LogOut,
  FileText,
  Sparkles,
  Rows3,
  Undo2,
} from 'lucide-react';
import {
  Badge,
  Button,
  FormField,
  Input,
  Modal,
  PageHeader,
  Select,
  Toast,
  Toggle,
} from './ui';
import { useVexMotion } from '../lib/motion';
import { useAppState } from '../context/AppStateContext';
import { applyAppearancePreferences } from '../lib/session';

/* ── Settings Group & Row Primitives ──────────────────────────────────────── */
const SettingsGroup = ({ title, children, description, variants }) => (
  <Motion.section variants={variants}>
    <div className="px-1 mb-2.5">
      <h3 className="kicker">{title}</h3>
      {description && <p className="vex-caption mt-1">{description}</p>}
    </div>
    <div className="vex-card-solid overflow-hidden divide-y divide-line-faint">
      {children}
    </div>
  </Motion.section>
);

const SettingRow = ({
  icon,
  label,
  description,
  control,
  value,
  badge,
}) => {
  const Icon = icon;
  return (
    <div className="group flex flex-col sm:flex-row sm:items-center gap-3.5 px-4 py-3.5 transition-colors hover:bg-white/[0.02]">
      <div className="flex items-center gap-3.5 flex-1 min-w-0">
        <div className="vex-icon-well w-8 h-8 rounded-lg flex items-center justify-center flex-shrink-0 transition-colors group-hover:bg-white/[0.08]">
          <Icon
            className="w-4 h-4 text-muted transition-colors group-hover:text-ink-soft"
            strokeWidth={1.6}
          />
        </div>
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <p className="text-[14px] font-medium text-ink leading-snug">{label}</p>
            {badge}
          </div>
          {description && (
            <p className="text-[12.5px] text-muted mt-0.5 leading-relaxed">
              {description}
            </p>
          )}
        </div>
      </div>
      <div className="flex items-center gap-3 sm:justify-end flex-shrink-0 pl-11 sm:pl-0">
        {value && <span className="text-[13px] text-muted">{value}</span>}
        {control}
      </div>
    </div>
  );
};

const DIFFICULTY_OPTIONS = [
  { value: 'foundational', label: 'Foundational' },
  { value: 'standard', label: 'Standard' },
  { value: 'advanced', label: 'Advanced' },
];

const LOCATION_OPTIONS = [
  'India',
  'Bangalore',
  'Hyderabad',
  'Pune',
  'Mumbai',
  'Delhi NCR',
  'Remote',
];

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

const cloneSettings = (s) => ({
  appearance: { ...s.appearance },
  ai: { ...s.ai },
  preferences: { ...s.preferences },
  notifications: { ...s.notifications },
});

const Settings = () => {
  const navigate = useNavigate();
  const vexMotion = useVexMotion();
  const {
    displayUser,
    isAuthenticated,
    settings,
    updateProfile,
    saveUserSettings,
    resetUserSettings,
    signOut,
  } = useAppState();

  const [draftProfile, setDraftProfile] = useState(() => ({
    name: displayUser.name,
    email: displayUser.email,
  }));
  const [draftSettings, setDraftSettings] = useState(() => cloneSettings(settings));
  const [profileErrors, setProfileErrors] = useState({});
  const [resetModalOpen, setResetModalOpen] = useState(false);
  const [toast, setToast] = useState(null);

  useEffect(() => {
    if (!toast) return undefined;
    const id = window.setTimeout(() => setToast(null), 3000);
    return () => window.clearTimeout(id);
  }, [toast]);

  // Apply appearance prefs live on toggle; restore saved prefs if user navigates away unsaved.
  useEffect(() => {
    applyAppearancePreferences(draftSettings);
  }, [draftSettings]);

  useEffect(() => {
    return () => {
      applyAppearancePreferences(settings);
    };
  }, [settings]);

  const isDirty = useMemo(() => {
    const profileChanged =
      draftProfile.name.trim() !== displayUser.name.trim() ||
      draftProfile.email.trim().toLowerCase() !== displayUser.email.trim().toLowerCase();
    const settingsChanged = JSON.stringify(draftSettings) !== JSON.stringify(settings);
    return profileChanged || settingsChanged;
  }, [draftProfile, displayUser, draftSettings, settings]);

  const updateGroup = (group, patch) => {
    setDraftSettings((prev) => ({
      ...prev,
      [group]: { ...prev[group], ...patch },
    }));
  };

  const handleSave = () => {
    const errors = {};
    const cleanName = draftProfile.name.trim();
    const cleanEmail = draftProfile.email.trim().toLowerCase();

    if (!cleanName) errors.name = 'Display name is required.';
    else if (cleanName.length < 2) errors.name = 'Name must be at least 2 characters.';

    if (!cleanEmail) errors.email = 'Email address is required.';
    else if (!EMAIL_RE.test(cleanEmail)) errors.email = 'Enter a valid email address.';

    setProfileErrors(errors);
    if (Object.keys(errors).length > 0) {
      setToast({
        variant: 'error',
        title: 'Check profile fields',
        message: 'Fix the highlighted fields before saving.',
      });
      return;
    }

    updateProfile({ name: cleanName, email: cleanEmail });
    const saved = saveUserSettings(draftSettings);
    setDraftProfile({ name: cleanName, email: cleanEmail });
    setDraftSettings(cloneSettings(saved));
    setToast({
      variant: 'success',
      title: 'Changes saved',
      message: 'Your profile and preferences are saved locally.',
    });
  };

  const handleDiscard = () => {
    setDraftProfile({ name: displayUser.name, email: displayUser.email });
    setDraftSettings(cloneSettings(settings));
    setProfileErrors({});
    applyAppearancePreferences(settings);
    setToast({ variant: 'info', message: 'Unsaved changes discarded.' });
  };

  const handleConfirmReset = () => {
    const fresh = resetUserSettings();
    setDraftSettings(cloneSettings(fresh));
    setResetModalOpen(false);
    setToast({
      variant: 'info',
      title: 'Defaults restored',
      message: 'All preferences have been reset to default values.',
    });
  };

  const handleSignOut = () => {
    signOut();
    navigate('/login');
  };

  return (
    <div className="max-w-[760px] mx-auto space-y-7 pb-24">
      <PageHeader
        kicker="Settings"
        title="Settings."
        subtitle="Manage your profile, appearance, AI defaults, notifications, and local workspace data."
        actions={
          <Badge variant={isAuthenticated ? 'success' : 'neutral'} dot>
            {isAuthenticated ? (displayUser.isDemo ? 'Demo session' : 'Local account') : 'Guest session'}
          </Badge>
        }
      />

      <Motion.div
        variants={vexMotion.staggerContainer(0.045, 0.04)}
        initial="hidden"
        animate="visible"
        className="space-y-7"
      >
        {/* Profile / Account */}
        <SettingsGroup
          title="Profile & Account"
          description="Displayed in your workspace greeting, top bar, and local account profile."
          variants={vexMotion.staggerItem}
        >
          <div className="p-4 sm:p-5 grid grid-cols-1 sm:grid-cols-2 gap-4">
            <FormField label="Display Name" htmlFor="settings-name" error={profileErrors.name}>
              <Input
                id="settings-name"
                type="text"
                value={draftProfile.name}
                onChange={(e) => {
                  setDraftProfile((prev) => ({ ...prev, name: e.target.value }));
                  if (profileErrors.name) setProfileErrors((p) => ({ ...p, name: undefined }));
                }}
                placeholder="Your name"
                leftIcon={User}
                error={Boolean(profileErrors.name)}
              />
            </FormField>

            <FormField label="Email Address" htmlFor="settings-email" error={profileErrors.email}>
              <Input
                id="settings-email"
                type="email"
                value={draftProfile.email}
                onChange={(e) => {
                  setDraftProfile((prev) => ({ ...prev, email: e.target.value }));
                  if (profileErrors.email) setProfileErrors((p) => ({ ...p, email: undefined }));
                }}
                placeholder="you@example.com"
                leftIcon={Mail}
                error={Boolean(profileErrors.email)}
              />
            </FormField>
          </div>
        </SettingsGroup>

        {/* Appearance & Motion */}
        <SettingsGroup
          title="Appearance & Motion"
          description="Changes preview immediately and persist when you save."
          variants={vexMotion.staggerItem}
        >
          <SettingRow
            icon={Moon}
            label="Theme"
            description="AIVA uses the curated VEX monochrome obsidian palette."
            badge={<Badge variant="neutral">Obsidian Dark</Badge>}
          />
          <SettingRow
            icon={SlidersHorizontal}
            label="Reduce motion"
            description="Minimize transitions, hover lift, ambient glow, and number count-up."
            control={
              <Toggle
                ariaLabel="Toggle reduce motion"
                checked={draftSettings.appearance.reduceMotion}
                onChange={(checked) => updateGroup('appearance', { reduceMotion: checked })}
              />
            }
          />
          <SettingRow
            icon={Rows3}
            label="Compact density"
            description="Tighter navigation and workspace spacing for focused desktop work."
            value={draftSettings.appearance.compact ? 'Compact' : 'Comfortable'}
            control={
              <Toggle
                ariaLabel="Toggle compact layout density"
                checked={draftSettings.appearance.compact}
                onChange={(checked) => updateGroup('appearance', { compact: checked })}
              />
            }
          />
          <SettingRow icon={Globe} label="Language" value="English (India)" />
        </SettingsGroup>

        {/* AI Assistant & Interview Defaults */}
        <SettingsGroup
          title="AI Assistant & Interview Defaults"
          description="Configure audio cues, transcript storage, and preferred mock interview difficulty."
          variants={vexMotion.staggerItem}
        >
          <SettingRow
            icon={Volume2}
            label="Voice & audio cues"
            description="Let the AI interviewer speak questions and feedback aloud."
            control={
              <Toggle
                ariaLabel="Toggle voice and audio cues"
                checked={draftSettings.ai.voiceEnabled}
                onChange={(checked) => updateGroup('ai', { voiceEnabled: checked })}
              />
            }
          />
          <SettingRow
            icon={FileText}
            label="Auto-save interview transcripts"
            description="Keep session transcripts saved locally for post-interview review."
            control={
              <Toggle
                ariaLabel="Toggle auto-save interview transcripts"
                checked={draftSettings.ai.autoSaveTranscripts}
                onChange={(checked) => updateGroup('ai', { autoSaveTranscripts: checked })}
              />
            }
          />
          <SettingRow
            icon={Bot}
            label="Detailed feedback"
            description="Include strengths, gaps, and a model answer breakdown."
            control={
              <Toggle
                ariaLabel="Toggle detailed feedback"
                checked={draftSettings.ai.detailedFeedback}
                onChange={(checked) => updateGroup('ai', { detailedFeedback: checked })}
              />
            }
          />
          <SettingRow
            icon={Sparkles}
            label="Auto-generate application answers"
            description="Draft tailored responses automatically during Smart Apply."
            control={
              <Toggle
                ariaLabel="Toggle auto-generate application answers"
                checked={draftSettings.ai.autoGenerateAnswers}
                onChange={(checked) => updateGroup('ai', { autoGenerateAnswers: checked })}
              />
            }
          />
          <SettingRow
            icon={SlidersHorizontal}
            label="Preferred interview mode"
            description="Default difficulty curve for new practice interviews."
            control={
              <Select
                aria-label="Preferred interview difficulty"
                value={draftSettings.ai.interviewDifficulty}
                onChange={(e) => updateGroup('ai', { interviewDifficulty: e.target.value })}
                className="w-[152px] py-2 text-[13px]"
              >
                {DIFFICULTY_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </Select>
            }
          />
        </SettingsGroup>

        {/* Job Search Preferences */}
        <SettingsGroup
          title="Job Search Preferences"
          description="Default behavior for the Resume Analyzer and Job Search Agent."
          variants={vexMotion.staggerItem}
        >
          <SettingRow
            icon={MapPin}
            label="Default job location"
            description="Pre-filled search region when finding matching roles."
            control={
              <Select
                aria-label="Default job location"
                value={draftSettings.preferences.defaultLocation}
                onChange={(e) => updateGroup('preferences', { defaultLocation: e.target.value })}
                className="w-[152px] py-2 text-[13px]"
              >
                {LOCATION_OPTIONS.map((loc) => (
                  <option key={loc} value={loc}>
                    {loc}
                  </option>
                ))}
              </Select>
            }
          />
          <SettingRow
            icon={Bot}
            label="Auto-match on upload"
            description="Automatically run job ranking when a resume is uploaded."
            control={
              <Toggle
                ariaLabel="Toggle auto-match on upload"
                checked={draftSettings.preferences.autoMatch}
                onChange={(checked) => updateGroup('preferences', { autoMatch: checked })}
              />
            }
          />
          <SettingRow
            icon={SlidersHorizontal}
            label="Save practice history"
            description="Retain assessment and interview summaries in local storage."
            control={
              <Toggle
                ariaLabel="Toggle save practice history"
                checked={draftSettings.preferences.saveHistory}
                onChange={(checked) => updateGroup('preferences', { saveHistory: checked })}
              />
            }
          />
        </SettingsGroup>

        {/* Notifications */}
        <SettingsGroup
          title="Notifications"
          description="Choose which tracker updates, reminders, and summaries you prefer."
          variants={vexMotion.staggerItem}
        >
          <SettingRow
            icon={Bell}
            label="New job matches"
            description="When matching roles align with your indexed resume."
            control={
              <Toggle
                ariaLabel="Toggle new job matches notifications"
                checked={draftSettings.notifications.newMatches}
                onChange={(checked) => updateGroup('notifications', { newMatches: checked })}
              />
            }
          />
          <SettingRow
            icon={Clock}
            label="Interview reminders"
            description="Reminders ahead of scheduled mock or recruiter interviews."
            control={
              <Toggle
                ariaLabel="Toggle interview reminders"
                checked={draftSettings.notifications.interviewReminders}
                onChange={(checked) =>
                  updateGroup('notifications', { interviewReminders: checked })
                }
              />
            }
          />
          <SettingRow
            icon={Mail}
            label="Application tracker updates"
            description="Alert when an application moves through pipeline stages."
            control={
              <Toggle
                ariaLabel="Toggle application tracker updates"
                checked={draftSettings.notifications.applicationStatus}
                onChange={(checked) =>
                  updateGroup('notifications', { applicationStatus: checked })
                }
              />
            }
          />
          <SettingRow
            icon={Bell}
            label="Assessment summaries"
            description="Weekly digest of aptitude, coding, and interview progress."
            control={
              <Toggle
                ariaLabel="Toggle assessment summaries"
                checked={draftSettings.notifications.weeklyReport}
                onChange={(checked) => updateGroup('notifications', { weeklyReport: checked })}
              />
            }
          />
        </SettingsGroup>

        {/* Data & Danger Zone */}
        <SettingsGroup
          title="Data & Danger Zone"
          description="Restore default settings or end your current session."
          variants={vexMotion.staggerItem}
        >
          <SettingRow
            icon={RotateCcw}
            label="Reset to defaults"
            description="Restore all appearance, AI, job search, and notification toggles."
            control={
              <Button
                variant="secondary"
                size="sm"
                leftIcon={RotateCcw}
                onClick={() => setResetModalOpen(true)}
              >
                Reset
              </Button>
            }
          />
          <SettingRow
            icon={LogOut}
            label="Sign out"
            description="Clear the active local session and return to the Sign In screen."
            control={
              <Button
                variant="danger"
                size="sm"
                leftIcon={LogOut}
                onClick={handleSignOut}
              >
                Sign Out
              </Button>
            }
          />
        </SettingsGroup>

        {/* About */}
        <SettingsGroup title="About" variants={vexMotion.staggerItem}>
          <SettingRow icon={Info} label="Version" value="1.0.0" />
          <SettingRow
            icon={Info}
            label="Storage"
            description="Profile and preferences are stored locally in this browser."
            value="Local Persistence"
          />
        </SettingsGroup>
      </Motion.div>

      {/* Floating Unsaved Changes Action Bar — Hairline Beam + Magnetic Save */}
      <AnimatePresence>
        {isDirty && (
          <Motion.div
            variants={vexMotion.toast}
            initial="hidden"
            animate="visible"
            exit="exit"
            role="region"
            aria-label="Unsaved changes"
            className="vex-action-bar vex-action-bar-beam fixed bottom-5 left-1/2 -translate-x-1/2 z-40 w-[calc(100%-2rem)] max-w-[680px] px-4 py-3 flex items-center justify-between gap-3"
          >
            <div className="flex items-center gap-2.5 min-w-0 relative z-10">
              <span className="vex-pulse-ring text-warning" aria-hidden="true">
                <span className="status-dot bg-warning" />
              </span>
              <p className="text-[13px] font-medium text-ink truncate">
                You have unsaved changes
              </p>
            </div>
            <div className="flex items-center gap-2 flex-shrink-0 relative z-10">
              <Button
                variant="ghost"
                size="sm"
                leftIcon={Undo2}
                onClick={handleDiscard}
              >
                Discard
              </Button>
              <Button
                variant="primary"
                size="sm"
                magnetic
                leftIcon={Save}
                onClick={handleSave}
              >
                Save Changes
              </Button>
            </div>
          </Motion.div>
        )}
      </AnimatePresence>

      {/* Reset Confirmation Modal */}
      <Modal
        open={resetModalOpen}
        onClose={() => setResetModalOpen(false)}
        kicker="Confirm reset"
        title="Reset all preferences to defaults?"
        description="Appearance, AI defaults, job search preferences, and notification settings will be restored immediately. Your profile account stays signed in."
        footer={
          <>
            <Button variant="secondary" size="sm" onClick={() => setResetModalOpen(false)}>
              Cancel
            </Button>
            <Button variant="danger" size="sm" leftIcon={RotateCcw} onClick={handleConfirmReset}>
              Reset Defaults
            </Button>
          </>
        }
      />

      <Toast
        open={Boolean(toast)}
        variant={toast?.variant}
        title={toast?.title}
        message={toast?.message}
        onDismiss={() => setToast(null)}
      />
    </div>
  );
};

export default Settings;

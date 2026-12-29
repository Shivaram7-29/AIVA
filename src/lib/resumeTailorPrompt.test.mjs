import test from 'node:test';
import assert from 'node:assert/strict';
import {
  CHATGPT_URL,
  buildResumeTailorPrompt,
  copyPromptToClipboard,
  openChatGpt,
} from './resumeTailorPrompt.js';

test('prompt changes dynamically when a different job is selected', () => {
  const jobA = {
    title: 'Backend Developer Intern',
    company: 'Acme Cloud',
    location: 'Bangalore',
    employment_type: 'Full Time',
    description: 'Build REST APIs using Python and FastAPI for B.Tech 2026 batch.',
    matched_skills: ['Python', 'FastAPI'],
    missing_skills: ['Docker'],
  };
  const jobB = {
    title: 'Frontend Engineer',
    company: 'Orbit Labs',
    location: 'Remote',
    employment_type: 'Contract',
    description: 'Create accessible React interfaces with TypeScript and Tailwind CSS.',
    matched_skills: ['React'],
    missing_skills: ['TypeScript'],
  };

  const promptA = buildResumeTailorPrompt(jobA);
  const promptB = buildResumeTailorPrompt(jobB);

  assert.notEqual(promptA, promptB);
  assert.match(promptA, /Backend Developer Intern/);
  assert.match(promptA, /Acme Cloud/);
  assert.match(promptA, /Build REST APIs using Python and FastAPI/);
  assert.doesNotMatch(promptA, /Orbit Labs/);

  assert.match(promptB, /Frontend Engineer/);
  assert.match(promptB, /Orbit Labs/);
  assert.match(promptB, /Create accessible React interfaces/);
  assert.doesNotMatch(promptB, /Acme Cloud/);
});

test('missing job information is handled safely without inventing details', () => {
  const prompt = buildResumeTailorPrompt({ title: 'Software Trainee' });

  assert.match(prompt, /Job Title: Software Trainee/);
  assert.match(prompt, /Company Name: Not provided in job listing/);
  assert.match(prompt, /Location: Not provided in job listing/);
  assert.match(prompt, /Employment Type: Not provided in job listing/);
  assert.match(prompt, /Not provided in the job listing/);
});

test('prompt includes required recruiter instructions and honesty rules', () => {
  const prompt = buildResumeTailorPrompt({
    title: 'Graduate Engineer',
    company: 'Nova Systems',
    description: 'Seeking fresher with SQL and Python skills.',
  });

  assert.match(prompt, /expert technical recruiter/i);
  assert.match(prompt, /top 10 ATS keywords/i);
  assert.match(prompt, /hard eligibility requirements/i);
  assert.match(prompt, /WAIT for my reply before analysing/i);
  assert.match(prompt, /Found Keywords vs\. Missing Keywords/i);
  assert.match(prompt, /before-and-after bullet point rewrites/i);
  assert.match(prompt, /three-line professional summary/i);
  assert.match(prompt, /\[MEASURE: \.\.\.\]/);
});

test('copyPromptToClipboard copies the complete generated prompt', async () => {
  let copiedText = '';
  const fakeNavigator = {
    clipboard: {
      writeText: async (text) => {
        copiedText = text;
      },
    },
  };
  const prompt = buildResumeTailorPrompt({
    title: 'QA Engineer',
    company: 'Veritas Tech',
    description: 'Automated testing with Playwright.',
  });

  const result = await copyPromptToClipboard(prompt, fakeNavigator);
  assert.equal(result, true);
  assert.equal(copiedText, prompt);
});

test('openChatGpt opens https://chatgpt.com/ in a new browser tab', () => {
  let openedArgs = null;
  const fakeWindow = {
    open: (...args) => {
      openedArgs = args;
      return { closed: false };
    },
  };

  openChatGpt(fakeWindow);
  assert.deepEqual(openedArgs, [CHATGPT_URL, '_blank', 'noopener,noreferrer']);
  assert.equal(CHATGPT_URL, 'https://chatgpt.com/');
});

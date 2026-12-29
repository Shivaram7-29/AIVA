import test from 'node:test';
import assert from 'node:assert/strict';
import {
  clearAllJobSearchStates,
  clearJobSearchStateForUser,
  readJobSearchState,
  serializeJobSearchState,
  writeJobSearchState,
} from './jobSearchPersistence.js';

const makeMemoryStorage = () => {
  const store = new Map();
  return {
    get length() {
      return store.size;
    },
    key(index) {
      return Array.from(store.keys())[index] ?? null;
    },
    getItem(k) {
      return store.has(k) ? store.get(k) : null;
    },
    setItem(k, v) {
      store.set(k, String(v));
    },
    removeItem(k) {
      store.delete(k);
    },
  };
};

test('preserves job search results, filters, and resume metadata across navigation/refresh without storing File', () => {
  const storage = makeMemoryStorage();
  const userA = { id: 'usr_a', email: 'a@example.com' };

  const fakeFile = { name: 'resume.pdf', size: 12345, type: 'application/pdf' };
  const state = {
    file: fakeFile,
    resumeMeta: { name: 'resume.pdf', size: 12345, type: 'application/pdf' },
    currentStep: 4,
    profile: { name: 'Alice', programming_languages: ['Python'] },
    matchedJobs: [
      { job_id: 'job-1', title: 'AI Intern', company: 'Company A' },
      { job_id: 'job-2', title: 'Backend Intern', company: 'Company B' },
    ],
    searchQueries: ['Python Developer'],
    location: 'Bangalore',
    targetRole: 'AI Engineer',
  };

  assert.equal(writeJobSearchState(userA, state, storage), true);

  const restored = readJobSearchState(userA, storage);
  assert.equal(restored.currentStep, 4);
  assert.equal(restored.matchedJobs.length, 2);
  assert.equal(restored.matchedJobs[0].company, 'Company A');
  assert.equal(restored.matchedJobs[1].company, 'Company B');
  assert.equal(restored.location, 'Bangalore');
  assert.equal(restored.targetRole, 'AI Engineer');
  assert.deepEqual(restored.resumeMeta, { name: 'resume.pdf', size: 12345, type: 'application/pdf' });
  assert.equal(restored.file, null);
});

test('isolates saved job search state per authenticated user', () => {
  const storage = makeMemoryStorage();
  const userA = { id: 'usr_a', email: 'a@example.com' };
  const userB = { id: 'usr_b', email: 'b@example.com' };

  writeJobSearchState(
    userA,
    {
      currentStep: 4,
      matchedJobs: [{ job_id: 'job-1', title: 'AI Intern', company: 'Company A' }],
      location: 'Remote',
      targetRole: 'ML Engineer',
    },
    storage
  );

  const restoredB = readJobSearchState(userB, storage);
  assert.equal(restoredB.currentStep, 0);
  assert.deepEqual(restoredB.matchedJobs, []);
});

test('clears all job search state on signOut and clears single user state on New Search', () => {
  const storage = makeMemoryStorage();
  const userA = { id: 'usr_a', email: 'a@example.com' };
  const userB = { id: 'usr_b', email: 'b@example.com' };

  writeJobSearchState(
    userA,
    { currentStep: 4, matchedJobs: [{ job_id: '1', company: 'A' }] },
    storage
  );
  writeJobSearchState(
    userB,
    { currentStep: 4, matchedJobs: [{ job_id: '2', company: 'B' }] },
    storage
  );

  clearJobSearchStateForUser(userA, storage);
  assert.equal(readJobSearchState(userA, storage).currentStep, 0);
  assert.equal(readJobSearchState(userB, storage).currentStep, 4);

  clearAllJobSearchStates(storage);
  assert.equal(readJobSearchState(userB, storage).currentStep, 0);
});

test('serializeJobSearchState never leaves transient loading step 1-3 stuck on restore', () => {
  const serialized = serializeJobSearchState(
    { id: 'usr_a' },
    { currentStep: 2, matchedJobs: [] }
  );
  assert.equal(serialized.currentStep, 0);
});

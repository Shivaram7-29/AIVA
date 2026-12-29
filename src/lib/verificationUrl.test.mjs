import test from 'node:test';
import assert from 'node:assert/strict';
import { isDisallowedVerificationUrl, selectSafeVerificationUrl } from './verificationUrl.js';

test('rejects Adzuna search URLs and AIVA localhost URLs', () => {
  assert.equal(
    isDisallowedVerificationUrl('https://www.adzuna.in/search?q=The+candidate+is+eager+to+apply'),
    true
  );
  assert.equal(isDisallowedVerificationUrl('https://www.adzuna.com/jobs/search?what=python'), true);
  assert.equal(isDisallowedVerificationUrl('http://localhost:5173/dashboard'), true);
  assert.equal(isDisallowedVerificationUrl('http://127.0.0.1:8000/applications'), true);
  assert.equal(isDisallowedVerificationUrl(''), true);
});

test('preserves original external application URL for Verify Application Manually', () => {
  const externalAts = 'https://jobs.lever.co/acme/abc-123';
  const adzunaSearch = 'https://www.adzuna.in/search?q=The+candidate+is+eager+to+apply';

  assert.equal(
    selectSafeVerificationUrl(adzunaSearch, externalAts, 'http://localhost:5173/'),
    externalAts
  );
});

test('returns empty string when no valid external URL is available', () => {
  assert.equal(
    selectSafeVerificationUrl(
      'https://www.adzuna.in/search?q=python',
      'http://localhost:5173/dashboard',
      ''
    ),
    ''
  );
});

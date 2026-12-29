export const isDisallowedVerificationUrl = (url) => {
  const raw = String(url ?? '').trim();
  if (!raw) return true;
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    return true;
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return true;

  const host = parsed.hostname.toLowerCase();
  const path = parsed.pathname.toLowerCase();
  if (host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]') {
    return true;
  }
  if (host.includes('adzuna.')) {
    if (path.startsWith('/search') || path.includes('/jobs/search')) return true;
    if (parsed.searchParams.has('q') || parsed.searchParams.has('what') || parsed.searchParams.has('where')) {
      return true;
    }
  }
  return false;
};

export const selectSafeVerificationUrl = (...candidates) => {
  for (const candidate of candidates) {
    const cleaned = String(candidate ?? '').trim();
    if (cleaned && !isDisallowedVerificationUrl(cleaned)) {
      return cleaned;
    }
  }
  return '';
};

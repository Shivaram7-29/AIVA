export const CHATGPT_URL = 'https://chatgpt.com/';

const cleanText = (value) => {
  if (value === null || value === undefined) return '';
  return String(value).trim();
};

const uniqueList = (items) => {
  if (!Array.isArray(items)) return [];
  const seen = new Set();
  const out = [];
  for (const item of items) {
    const text = cleanText(item);
    if (!text) continue;
    const key = text.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      out.push(text);
    }
  }
  return out;
};

/**
 * Dynamically builds a job-specific, fresher-friendly resume-tailoring prompt
 * from the currently selected job listing. Never calls external AI APIs and
 * never invents missing job details.
 */
export const buildResumeTailorPrompt = (job = {}) => {
  const safeJob = job && typeof job === 'object' ? job : {};

  const title = cleanText(safeJob.title) || 'Not provided in job listing';
  const company = cleanText(safeJob.company) || 'Not provided in job listing';
  const location = cleanText(safeJob.location) || 'Not provided in job listing';
  const employmentType =
    cleanText(safeJob.employment_type || safeJob.contract_time || safeJob.contract_type) ||
    'Not provided in job listing';

  const description =
    cleanText(safeJob.description) ||
    cleanText(safeJob.match_summary) ||
    'Not provided in the job listing. Use only the job title, skills, and details explicitly listed above without inventing any additional job description requirements.';

  const skills = uniqueList([
    ...(Array.isArray(safeJob.required_skills) ? safeJob.required_skills : []),
    ...(Array.isArray(safeJob.qualifications) ? safeJob.qualifications : []),
    ...(Array.isArray(safeJob.matched_skills) ? safeJob.matched_skills : []),
    ...(Array.isArray(safeJob.missing_skills) ? safeJob.missing_skills : []),
  ]);
  const skillsBlock =
    skills.length > 0
      ? skills.join(', ')
      : 'Not separately listed; extract required skills and qualifications strictly from the job description above.';

  const eligibility =
    cleanText(safeJob.eligibility || safeJob.eligibility_requirements) ||
    'Not separately specified; extract only hard eligibility requirements (batch, degree, branch, marks, location, experience) explicitly stated in the job description above.';

  return [
    'Act as an expert technical recruiter and fresher-friendly ATS resume coach.',
    '',
    'TARGET JOB DETAILS:',
    `- Job Title: ${title}`,
    `- Company Name: ${company}`,
    `- Location: ${location}`,
    `- Employment Type: ${employmentType}`,
    `- Required Skills & Qualifications: ${skillsBlock}`,
    `- Eligibility Requirements: ${eligibility}`,
    '',
    'COMPLETE JOB DESCRIPTION:',
    '"""',
    description,
    '"""',
    '',
    'YOUR TASK & WORKFLOW (FOLLOW IN ORDER):',
    '1. Extract the top 10 ATS keywords from the job description above, in priority order, using the job description\'s own exact wording.',
    '2. Identify any hard eligibility requirements (such as batch/graduation year, degree, branch, minimum marks/CGPA, location, and experience). Never invent requirements that are not explicitly specified in the job details above.',
    '3. Ask me to paste my current resume and WAIT for my reply before analysing my resume or suggesting any edits.',
    '',
    'ONCE I PASTE MY RESUME, DO ALL OF THE FOLLOWING:',
    '4. Compare my resume against the job description and list Found Keywords vs. Missing Keywords, citing actual evidence from my resume for every found keyword.',
    '5. Suggest truthful before-and-after bullet point rewrites without inventing any experience, projects, tools, or achievements.',
    '6. Identify skill gaps honestly.',
    '7. Suggest the best project and section ordering tailored to this specific role.',
    '8. Write a fresher-friendly, role-specific three-line professional summary grounded strictly in my actual resume.',
    '9. Verify that every claimed skill in the tailored resume is supported by actual experience or projects.',
    '',
    'STRICT RESUME HONESTY RULES:',
    '- Never invent metrics or numbers. Use [MEASURE: ...] wherever a real measurement is missing.',
    '- Never claim a tool, framework, or technology that I have not actually used.',
    '- Explain missing skills honestly in the gap analysis instead of adding them to the resume.',
    '- Avoid keyword stuffing and generic tutorial-style project descriptions.',
    '- Keep the tone clear, concise, and appropriate for a fresher/early-career candidate.',
  ].join('\n');
};

export const copyPromptToClipboard = async (text, navigatorObj = typeof navigator !== 'undefined' ? navigator : null) => {
  const value = String(text ?? '');
  if (!value) return false;
  if (navigatorObj?.clipboard?.writeText) {
    await navigatorObj.clipboard.writeText(value);
    return true;
  }
  if (typeof document !== 'undefined') {
    const textarea = document.createElement('textarea');
    textarea.value = value;
    textarea.setAttribute('readonly', '');
    textarea.style.position = 'fixed';
    textarea.style.opacity = '0';
    document.body.appendChild(textarea);
    textarea.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(textarea);
    return ok;
  }
  return false;
};

export const openChatGpt = (windowObj = typeof window !== 'undefined' ? window : null) => {
  if (!windowObj?.open) return null;
  return windowObj.open(CHATGPT_URL, '_blank', 'noopener,noreferrer');
};

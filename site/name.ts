// What the site and the home screen app are called. Cloudflare's builds say which branch they're for, so
// pull request previews get their own name and an installed one can't be mistaken for the real thing.
// (Short, because iPhones cut home screen names off at about 12 letters.)
const branch = process.env.WORKERS_CI_BRANCH;
export const name = branch && branch !== 'main' ? 'Albums PR' : 'Albums';

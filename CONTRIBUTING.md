# Contributing to InfoHub

Thanks for helping. Bug reports, fixes and new collectors are all welcome.

## Before you start

- For anything larger than a small fix, open an issue first so we can agree on
  the approach.
- By contributing you agree that your work is released under the
  [AGPL-3.0](LICENSE), the license of this project.

## Development setup

```bash
cp .env.example .env            # set POSTGRES_PASSWORD
docker compose up -d --build    # full stack on http://localhost:8099
```

Backend (Python 3.12, FastAPI, SQLAlchemy):

```bash
cd backend
pip install -r requirements.txt
python -m unittest discover -s tests
```

The unit tests need neither network nor PostgreSQL; integration tests that do
are skipped automatically.

Web (React, Vite, Tailwind, TypeScript):

```bash
cd web
npm ci
npm run dev                      # proxies /api to localhost:8000
npx tsc --noEmit -p tsconfig.json
npx vite build
```

## Guidelines

- Keep pull requests focused: one change, with a short description of why.
- Add or update a test in `backend/tests/` for backend behaviour changes.
- `tsc --noEmit` and `vite build` must pass; CI runs both plus the backend tests.
- The UI is in Simplified Chinese; keep new strings consistent with the
  surrounding wording.
- Never commit secrets, `.env`, session files or anything under `store/`.
- New source kinds go in `backend/app/collectors/` (one module per kind) and are
  registered in the worker.

## Translating InfoHub

UI strings live in one file, `web/src/lib/i18n.ts`. It has no dependencies.

- `zh` is the source dictionary. Its nested keys (`auth.login.title`,
  `plan.redeem.success`, ...) are the canonical list, and `MessageKey` is the
  typed union of them.
- `en` is typed as a deep partial of `zh`. Any key that is missing falls back to
  Chinese, so you can translate one screen at a time. Auth and the plan page are
  done. Onboarding, "Add subscription" and the article list are still to do.
- Components call `t('some.key')`, or `t('some.key', { name })` for strings with
  `{name}` placeholders. Put placeholders in the dictionary, never build sentences
  by concatenation in the component.
- `getLocale()` reads `localStorage['infohub.locale']` first. Until English
  is complete the default is `zh-CN`, even in browsers set to English. To test
  English, run `localStorage.setItem('infohub.locale', 'en')` in the console and
  reload.
- Use `formatDate` and `formatTime` (wrappers around `Intl.DateTimeFormat`) for
  locale-aware dates instead of hard-coding `'zh-CN'`.

To add a language, add it to `Locale` and `LOCALES`, then add a
`DeepPartial<Dict>` dictionary to `DICTS`. Not every screen uses `t()` yet. Moving
a component's strings into `zh` without changing the Chinese text is a welcome
pull request.

## Reporting bugs

Use the bug report template. Include the version or commit, how you deploy
(`docker compose`, profiles in use), what you expected and what happened, and
relevant log lines (`docker compose logs api worker`). Remove tokens and
passwords from logs before posting.

Security issues: see [SECURITY.md](SECURITY.md), do not open a public issue.

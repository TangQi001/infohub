# Security Policy

## Reporting a vulnerability

Please **do not** open a public issue for security problems. Use GitHub's
private vulnerability reporting ("Security" tab -> "Report a vulnerability") on
this repository. Include the affected version or commit, a description, and
steps to reproduce. We aim to acknowledge reports within a week.

## Supported versions

Only the latest release / the default branch receives security fixes.

## Deployment notes

- Set a strong `POSTGRES_PASSWORD`, `INFOHUB_AUTH_TOKEN` and `INFOHUB_SECRET_KEY`
  (`scripts/install.sh` generates them). Keep `.env` and
  `$INFOHUB_STORE/app/secret.key` private and backed up.
- Change the generated admin password after the first login and delete
  `$INFOHUB_STORE/app/initial-admin-password.txt`.
- Self-registration is closed by default. Opening it lets anyone create an
  account on your instance.
- Serve the site over HTTPS before exposing it to the internet, and set
  `INFOHUB_COOKIE_SECURE=true`.
- Platform logins (cookies) are stored encrypted with the vault key; anyone
  with that key and the database can act as those accounts.
- API tokens carry the permissions of their owner intersected with the chosen
  scopes. Give each integration its own token with the narrowest scopes and a
  short expiry.
- Use throwaway accounts for scraping-style collectors (X `auth_token`, search
  accounts).

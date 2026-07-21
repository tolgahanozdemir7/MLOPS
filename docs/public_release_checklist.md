# Public Release Checklist

Use this checklist before making the repository public on GitHub.

## 1. Secret scan
- [ ] Confirm no real API keys, tokens, passwords, private keys, or `.env` files are committed.
- [ ] Check the working tree for accidental secrets:

```bash
git grep -nE "(api[_-]?key|secret|token|password|private_key|BEGIN RSA|BEGIN PRIVATE KEY)" -- . ':!*.venv*' ':!**/site-packages/**'
```

- [ ] Verify `.env.example` only contains placeholders.
- [ ] Verify `.gitignore` excludes `.env`, key files, model binaries, and logs.

## 2. Commit cleanup
- [ ] Review `git status` and ensure only intended files are staged.
- [ ] Remove any temporary files, notebooks, exports, or local debug artifacts.
- [ ] Make sure no secrets exist in commit history before publishing.

Useful commands:

```bash
git status
git grep -nE "(sk-|pk-|secret|token|password)" -- .
```

## 3. App security baseline
- [ ] `SECRET_KEY` is required and at least 32 characters.
- [ ] `JWT_ISSUER` and `JWT_AUDIENCE` are set for production.
- [ ] Trusted hosts are restricted in production.
- [ ] CORS origins are explicit and not wildcarded for production.
- [ ] Admin-only routes remain protected.
- [ ] Security headers and rate limiting are enabled in the app bootstrap.

## 4. Runtime dependencies
- [ ] Production dependencies are pinned.
- [ ] Direct imports used by the code are listed in `requirements.txt`.
- [ ] Development-only tools remain in `requirements-dev.txt`.

## 5. API and docs sanity
- [ ] Public endpoints match the documented routes.
- [ ] Example requests in docs do not expose real credentials.
- [ ] README or release notes clearly state this is a template/demo unless production hardened.

## 6. Final pre-publish check
- [ ] Run the test suite.
- [ ] Re-run a secret scan against the repo root.
- [ ] Confirm GitHub repo settings do not expose secrets, release artifacts, or private branches.

## Recommended command set

```bash
pytest -q
git grep -nE "(api[_-]?key|secret|token|password|private_key|BEGIN RSA|BEGIN PRIVATE KEY)" -- . ':!**/.venv/**'
git status
```

## Release decision
- [ ] Approved for public GitHub release
- [ ] Blocked pending fixes

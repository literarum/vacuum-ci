# Vacuum v0.7.0 — One-click Launch & System Center

## Scope
Preserves the v0.6.0 application. Adds cross-platform launchers, local connection setup, consistent online SQLite backup, system inventory, and a searchable command palette (navigation only).

## Verified
- Baseline: 138 tests passed before changes.
- Final: 151 pytest tests passed (13 new). The Linux Python 3.13 environment had application dependencies installed already.
- Runtime test: starts a real Uvicorn server with a temporary simulated database, probes a nonce-bound `/api/health`, loads the index, starts a second launcher and confirms it reuses the same URL without replacing the running process.
- Port conflict fallback; exclusive lock; requirement fingerprint and failure handling (mocked pip subprocess); literal `.env` parser, secret file round trip, provider switch preserving files, URL checks.
- Backup: authenticated endpoint, SQLite integrity check, persisted record and provider marker, in-memory and file-backed DB. File-backed backup uses an independent connection and runs outside the async event loop.
- Python compileall, Node syntax checks, POSIX shell syntax, and HTML contracts.
- Attempted browser E2E with Chromium: blocked on navigation by `ERR_BLOCKED_BY_ADMINISTRATOR` even though local health returned HTTP 200. UI rendering, browser download and mobile interactions not verified.
- No Windows or macOS execution, no fresh network install from PyPI, no WinGet/Homebrew execution, no physical robot test. New cross-platform CI workflow has not run remotely.

## Design and operational decisions
- Start on 127.0.0.1 only; first try 8000, otherwise OS-selected port. Browser opens only after instance nonce and readiness match. No remote server or startup service installed.
- No privilege escalation. Windows bootstrap uses documented WinGet options if Python is missing. Existing Homebrew may install Python on user confirmation. Linux system package installation remains manual.
- Existing `.venv` reused; requirements fingerprint triggers pip install only when changed. No automatic deletion of user data or virtual environment.
- Connection setup is local and interactive; secrets are not sent to a web form. `VACUUM_TOKEN` for a physical provider is required; `.env` stored in project folder, mode 0600 on POSIX. Existing environment variables override file. No online credential verification.
- Switching provider with custom database path clears the path setting, not the database; separate default databases preserve prior provider data.
- Backup is a consistent SQLite snapshot; private home data may be included. No configuration file included. Restore is deliberately an offline manual operation, documented in README. Future scheduled tasks require inspection after restore.
- Palette uses existing DOM and navigation, does not trigger hardware operations, and is unavailable during manual drive.
- All v0.6.0 limitations persist, including physical manual drive and autonomous SLAM/firmware write.

## References
- Python venv: https://docs.python.org/3.13/library/venv.html
- Microsoft WinGet install: https://learn.microsoft.com/en-us/windows/package-manager/winget/install
- Python Windows: https://docs.python.org/3.13/using/windows.html

## Remaining risks
- First bootstrap depends on internet, package manager availability and wheel compatibility. The Windows package manager may require confirmations or another launch. No bundled Windows EXE or embedded Python runtime.
- Filesystem permissions and macOS Gatekeeper can require user action. Linux distributions may require python3-venv.
- Fresh install, GUI download and cross-platform behavior require actual runtime validation; CI prepared, not executed remotely.
- A separate manually started Uvicorn instance is not managed by the launcher lock. Avoid launching both against the same database.
- The archive does not contain `.env`, `.venv`, live databases, or local runtime state.
- GitHub `literarum/Vacuum` remote write access unavailable; local Git commit/bundle prepared.

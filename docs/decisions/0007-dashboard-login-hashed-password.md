# 0007 Dashboard login: one account, hashed password (2026-12-06)

Supersedes the login parts of 0005 ("password from `DASHBOARD_PASSWORD`", "key derived from the password").
Dima asked for "one admin profile, password in env or wherever is safe".

**Decision.**
- **One account**: `DASHBOARD_USER` (default `dima`) and `DASHBOARD_PASSWORD_HASH` in `.env` (git-ignored).
  The hash is scrypt n=2^15 r=8 p=1 with a 16-byte salt, written `scrypt:<log n>:<r>:<p>:<salt>:<hash>`
  (no `$`, which compose would expand). `dashboard hash-password` makes it; the password is typed twice, never
  echoed or stored. The old plain `DASHBOARD_PASSWORD` is still accepted (env vars are add-only) with a warning;
  the hash wins when both are set. A hash that does not parse, or whose parameters exceed the scrypt memory cap,
  stops the app at startup instead of failing every login later.
- **Session key is random per process**, never stored. Deriving it from anything in `.env` (as 0005 did from the
  password) would let whoever reads `.env` forge a cookie without cracking the hash. Cost: a restart logs every
  browser out, "Ține-mă conectat" included. Accepted: restarts are rare and logging in takes seconds.
- **Lockout**: five wrong passwords in 15 min lock logins for 15 min, login form and Basic auth alike. Checks run
  one at a time under a lock, with the lockout re-read inside, so parallel guesses cannot slip past it. A success
  does not reset the count. The lock is in memory; a restart clears it.
- **Known limit**: behind Docker's port mapping (or a reverse proxy) every client has the same address, so the
  lock is global: someone who can reach the login page can keep it locked. An existing session cookie is never
  locked out. Fine on 127.0.0.1 (the default). Before exposing the dashboard on a VPS, put it behind an SSH
  tunnel or a proxy with its own auth, or revisit this (per-client keys need trusted proxy headers).
- Cookies: HttpOnly, SameSite=Lax, Path=/, Secure under https. Responses: X-Frame-Options DENY, nosniff,
  Referrer-Policy same-origin.

**Why not** bcrypt/argon2: a compiled dependency and lock churn for one user; scrypt is memory-hard and in the
standard library. A users table: one person; it would be a third dashboard-owned table for nothing.

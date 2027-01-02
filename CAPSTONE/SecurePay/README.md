# SecurePay — Secure QR Code Payment Verification System

**Production-Hardened Simulated QR Payment Verification (Stages 1–5)**

## Project Overview

SecurePay is a role-based QR Code Payment Verification System designed to verify signed payment requests cryptographically, prevent tampering and replay attacks, and provide a simulated two-step payment confirmation and cancellation lifecycle.

- **Google Sign-In Only (OIDC + PKCE S256):** Google-verified accounts sign in via OAuth 2.0 / OIDC with `state`, `nonce`, PKCE S256, and single-flight JWKS key caching. Unknown Google accounts automatically onboard as `customer` (while admin/merchant accounts retain provisioned roles); account identity binds immutably to `google_sub`.
- **ECDSA P-256 Signed QR Generation (`Merchant`):** Canonical versioned QR payloads (`ver=1`) signed with NIST P-256 + SHA-256, integer minor units, 32-byte cryptographic nonces, bounded expiry, and optional deep-link QR URLs (`?v=1&qr=...`).
- **Two-Step Customer QR Verification & Pay/Cancel (`Customer`):** Browser `jsQR` camera/image/deep-link capture followed by authoritative backend ECDSA verification (`pending` → `verified`), issuing a short-lived single-use confirmation challenge before explicit `Pay` (`completed`) or `Cancel` (`cancelled`), with presentation-only hiding in customer history.
- **Replay Protection, Fraud Alerts & Durable Notifications (`PostgreSQL` + `Admin`):** Atomic conditional SQL transitions + `used_nonces` uniqueness, deterministic fraud alerts (`fraud_alerts`), transactional `notification_outbox` + recipient-and-role-scoped notifications, and Admin governance dashboards (`audit_logs`, `login_history`, `fraud_alerts`, `transactions`, `users`).
- **Production Hardening & Network Resilience:** Single-hop `ProxyFix`, defensive HTTP security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Cache-Control: no-store` on `/api/*`), thread-safe sliding-window OAuth rate limiting, `InFailedSqlTransaction` recovery, mid-session `401` expiry redirect, and Vercel same-origin `/api/*` proxying to Render.

> Setup & provisioning notes are in [docs/setup.md](docs/setup.md). Cryptographic payload & Stage 3 details are in [docs/stage3-security-and-performance.md](docs/stage3-security-and-performance.md).

---

## Technology Stack

### Frontend (`FRONTENED/`)
- React 18 + Vite 6 (`React.lazy` route splitting) + Tailwind CSS
- React Router (`react-router-dom`)
- Fetch API with `credentials: 'include'`, automatic `X-CSRF-Token`, GET deduplication, `AbortController` cancellation, bounded read retries, and mid-session `401` expiry handling
- `qrcode` + `jsqr` for client-side QR rendering/decoding (server remains authoritative)
- Vitest + React Testing Library

### Backend (`BACKENED/`)
- Python 3.11+ (verified on Python 3.13.7)
- Flask 3.1 + Flask-CORS + Gunicorn + Werkzeug `ProxyFix`
- Authlib 1.4 (`JsonWebToken`, `JsonWebKey`, PKCE S256) + `requests`
- Flask-SQLAlchemy + SQLAlchemy 2.0 + Flask-Migrate + Alembic + Psycopg 3 (`psycopg[binary]`)
- `cryptography` (ECDSA NIST P-256 + SHA-256)
- pytest

### Database & Hosting Architecture
- **Database:** Neon PostgreSQL (`sslmode=require`; SQLite is explicitly rejected; Alembic chain `0001_initial_schema` → `0002_google_only_auth` → `0003_stage3_qr_security` → `0004_stage4_pay_notifications`).
- **Frontend Hosting:** Vercel (`FRONTENED/vercel.json`) serving the SPA and proxying `/api/*` same-origin to Render.
- **Backend Hosting:** Render running Gunicorn (`gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 60 run:app`).

---

## Folder Structure

```text
SecurePay/
├── FRONTENED/
│   ├── package.json
│   ├── vercel.json
│   ├── vite.config.js
│   ├── index.html
│   └── src/
│       ├── components/
│       ├── context/
│       ├── hooks/
│       ├── layouts/
│       ├── pages/
│       │   ├── customer/
│       │   ├── merchant/
│       │   └── admin/
│       ├── routes/
│       ├── services/
│       ├── utils/
│       └── __tests__/
├── BACKENED/
│   ├── requirements.txt
│   ├── pytest.ini
│   ├── .env.example
│   ├── run.py
│   ├── config.py
│   ├── migrations/versions/
│   │   ├── 0001_initial_schema.py
│   │   ├── 0002_google_only_auth.py
│   │   ├── 0003_stage3_qr_security.py
│   │   └── 0004_stage4_pay_notifications.py
│   ├── app/
│   │   ├── __init__.py
│   │   ├── cli.py
│   │   ├── extensions.py
│   │   ├── models/
│   │   ├── routes/
│   │   ├── security/
│   │   ├── services/
│   │   └── utils/
│   └── tests/
├── docs/
│   ├── setup.md
│   └── stage3-security-and-performance.md
└── README.md
```

---

## Local Setup & Run Commands (Windows PowerShell)

### 1. Configure Environment Files

```powershell
Copy-Item BACKENED\.env.example BACKENED\.env
Copy-Item FRONTENED\.env.example FRONTENED\.env
```

Set Neon `DATABASE_URL`, a strong `SECRET_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and persistent ECDSA key configuration (`QR_SIGNING_KEY_PATH` or `QR_SIGNING_PRIVATE_KEY_PEM`) inside `BACKENED/.env`. Never commit `.env` or private keys.

### 2. Backend Installation, Migrations & Run

```powershell
cd BACKENED
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Apply migrations through 0004_stage4_pay_notifications
flask --app run db upgrade

# Generate ECDSA P-256 keypair in BACKENED/keys/
flask --app run generate-qr-keys

# Provision/promote admin or merchant accounts if needed
flask --app run bootstrap-admin --email "admin@gmail.com" --full-name "Admin User"

# Start Flask API on http://127.0.0.1:5000
python run.py
```

### 3. Frontend Installation & Run

```powershell
cd FRONTENED
npm install
npm run dev
```

Open `http://localhost:5173`.

---

## Core API Endpoints

| Method | Endpoint | Auth / Role | Purpose |
|---|---|---|---|
| `GET` | `/api/health` | Public | Database connectivity, schema revision, and `stage4_ready` status |
| `GET` | `/api/auth/csrf` | Public | Issue/retrieve session-bound CSRF token |
| `GET` | `/api/auth/google/login` | Public | Redirect to Google OIDC with `state`, `nonce`, and PKCE S256 |
| `GET` | `/api/auth/google/callback` | Public | Validate Google callback, resolve/onboard user, create server session |
| `POST` | `/api/auth/logout` | Auth + CSRF | Revoke server-side session, log event, clear cookie |
| `GET` | `/api/auth/me` | Authenticated | Return authenticated profile, unread notification count, and CSRF token |
| `GET` | `/api/notifications` | Auth (`customer`/`merchant`/`admin`) | List recipient-and-role-scoped notifications |
| `PATCH` | `/api/notifications/<id>/read` | Auth + CSRF | Mark an owned notification as read |
| `POST` | `/api/notifications/read-all` | Auth + CSRF | Mark all unread notifications for the signed-in role as read |
| `GET` | `/api/customer/dashboard` | `customer` | Customer verification/payment summary and recent history |
| `GET` | `/api/customer/payments` | `customer` | Filtered paginated payment history for the customer |
| `POST` | `/api/customer/verify-qr` | `customer` + CSRF | Verify ECDSA signature, expiry, merchant, and issue confirmation challenge |
| `POST` | `/api/customer/payments/confirm` | `customer` + CSRF | Confirm simulated payment (`completed`), consume nonce, stage outbox notifications |
| `POST` | `/api/customer/payments/cancel` | `customer` + CSRF | Cancel verified QR (`cancelled`), consume nonce, stage cancellation notifications |
| `POST` | `/api/customer/payments/<id>/hide` | `customer` + CSRF | Presentation-only hide from customer history (audit/ledger preserved) |
| `GET` | `/api/merchant/dashboard` | `merchant` | Merchant stats, completed simulated total, and recent requests |
| `GET` | `/api/merchant/requests` | `merchant` | Paginated QR requests and verified transactions owned by merchant |
| `POST` | `/api/merchant/qr-requests` | `merchant` + CSRF | Generate and persist an ECDSA P-256 signed QR payment request |
| `POST` | `/api/merchant/requests/<request_id>/cancel` | `merchant` + CSRF | Cancel merchant-owned `pending` QR request |
| `PATCH` | `/api/merchant/profile` | `merchant` + CSRF | Update editable merchant business display name (`merchant_code` immutable) |
| `GET` | `/api/admin/overview` | `admin` | Real PostgreSQL counts, recent transactions/activity, notification outbox health |
| `GET` | `/api/admin/users` | `admin` | Searchable paginated user directory |
| `PATCH` | `/api/admin/users/<id>/role` | `admin` + CSRF | Transactional `customer` ↔ `merchant` role switch with session revocation |
| `GET` | `/api/admin/audit-logs` | `admin` | Paginated `audit_logs` |
| `GET` | `/api/admin/login-history` | `admin` | Paginated authentication `login_history` |
| `GET` | `/api/admin/fraud-alerts` | `admin` | Filtered paginated `fraud_alerts` |
| `PATCH` | `/api/admin/fraud-alerts/<id>` | `admin` + CSRF | Update fraud alert status (`reviewed`, `investigating`, `resolved`, `dismissed`) |
| `GET` | `/api/admin/transactions` | `admin` | System-wide paginated QR ledger |

---

## Security Controls Summary

- **Google-only OIDC + PKCE S256:** No passwords stored; OAuth state and nonce are constant-time checked (`hmac.compare_digest`), single-use, and never logged.
- **Server-side sessions & cookies:** SHA-256 hashed session tokens stored in `user_sessions`; cookies carry `HttpOnly`, `SameSite=Lax`, and `Secure` (in production); role changes revoke active sessions.
- **CSRF, Origin & Security Headers:** State-changing endpoints enforce `X-CSRF-Token`, `Origin`/`Referer` validation against `FRONTEND_ORIGIN`, and defensive response headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on `/api/*`).
- **Authoritative RBAC & IDOR protection:** Server-enforced `@roles_required(...)` decorators and strict ownership checks across customer payments, merchant requests, and role-scoped notifications.
- **Cryptographic integrity & concurrency safety:** Canonical JSON (`allow_nan=False`), ECDSA P-256 SHA-256 signatures, integer minor-unit amounts, conditional SQL `UPDATE` checks (`expires_at` and `challenge_expires_at`), `used_nonces` unique constraints, and transactional `notification_outbox` delivery.

---

## Test & Build Commands (Windows PowerShell)

### Backend Compilation & Tests
```powershell
cd BACKENED
.\.venv\Scripts\python.exe -m compileall -q app config.py run.py
.\.venv\Scripts\pytest.exe -q -rs
```
- Unit/API/security tests use `InMemorySessionStub`; live PostgreSQL concurrency and schema tests in `tests/test_neon_live.py` run when `TEST_DATABASE_URL` points to an isolated PostgreSQL test database at revision `0004_stage4_pay_notifications`.

### Frontend Tests & Production Build
```powershell
cd FRONTENED
npm test
npm run build
```

---

## Production Deployment Architecture & Known Limitations

- **Vercel (`https://securepay-ten.vercel.app`):** Routes `/api/:path*` to Render (`https://securepay-b7z4.onrender.com/api/:path*`) so browser API calls and session cookies stay same-origin; SPA fallback serves `/index.html`.
- **Render (`https://securepay-b7z4.onrender.com`):** Expects `FLASK_ENV=production`, strong `SECRET_KEY`, Neon `DATABASE_URL`, Google OAuth credentials (`GOOGLE_REDIRECT_URI=https://securepay-ten.vercel.app/api/auth/google/callback`), `FRONTEND_ORIGIN=https://securepay-ten.vercel.app`, `SESSION_COOKIE_SECURE=true`, `SESSION_COOKIE_SAMESITE=Lax`, and persistent ECDSA signing key configuration (`QR_SIGNING_PRIVATE_KEY_PEM` + `QR_SIGNING_KEY_ID`).
- **Known Limitations:**
  - Simulated payment lifecycle only — no real bank, UPI, or card settlement occurs.
  - Render free-tier instances experience cold starts (~15–20 seconds after idle periods) before warm sub-second/1-second responses resume.
  - `SlidingWindowRateLimiter` uses per-process bounded in-memory state (matching single-worker Gunicorn `--workers 1 --threads 4`).
  - Live PostgreSQL tests (`tests/test_neon_live.py`) skip when `TEST_DATABASE_URL` is unset (used to protect production Neon from test mutations).

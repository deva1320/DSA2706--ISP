# SecurePay — Secure QR Code Payment Verification System

**Stage 3: ECDSA Signed QR Generation, Verification, Replay Protection, Fraud Alerts & Performance Optimization**

## Project Overview

SecurePay is a role-based QR Code Payment Verification System designed to prevent QR tampering, replay attacks, and unauthorized payment flows. Stages 1–3 implement:

- **Google Sign-In Only (OIDC + PKCE S256):** Any user with a Google-verified email can sign in and is automatically onboarded as `customer`; existing `merchant` and `admin` roles are preserved.
- **M1 — ECDSA P-256 Signed QR Generation (`Merchant`):** Canonical versioned QR payloads signed with NIST P-256 + SHA-256, integer minor units, cryptographic nonces, and bounded expiry.
- **M2 — Camera & Upload QR Verification (`Customer`):** Browser `jsQR` decoding with authoritative server-side verification and clear status results.
- **M3 — Replay Protection & Fraud Detection (`Admin`):** PostgreSQL unique-constraint nonce consumption (`used_nonces`), deterministic fraud alerts (`fraud_alerts`), and Admin review workflows (`audit_logs`).
- **Performance Optimization:** Single-query SQL aggregates, composite indexes, `React.lazy` route splitting, in-flight GET deduplication, and `AbortController` cancellation.

> Stage 3 cryptographic & performance details are documented in [docs/stage3-security-and-performance.md](docs/stage3-security-and-performance.md). Setup notes are in [docs/setup.md](docs/setup.md).

> Detailed setup, Google Cloud Console checklist, and data-safety migration notes are in [docs/setup.md](docs/setup.md).

---

## Technology Stack

### Frontend (`FRONTENED/`)
- React 18 + Vite 6 + JavaScript
- Tailwind CSS
- React Router (`react-router-dom`)
- Fetch API with credentialed cookies & `X-CSRF-Token`
- React Context (`AuthContext`)
- Lucide React icons (`lucide-react`)
- Vitest + React Testing Library

### Backend (`BACKENED/`)
- Python 3.11+ (verified on Python 3.13.7)
- Flask 3.1 + Flask-CORS
- Authlib 1.4 (`JsonWebToken`, `JsonWebKey`, `CodeIDToken`, PKCE S256) + `requests`
- Flask-SQLAlchemy + SQLAlchemy 2.0
- Flask-Migrate + Alembic
- Psycopg 3 (`psycopg[binary]`)
- pytest

### Database
- **Neon PostgreSQL** (`sslmode=require`; SQLite is explicitly rejected)

---

## Folder Structure

```text
SecurePay/
├── FRONTENED/
│   ├── package.json
│   ├── index.html
│   ├── vite.config.js
│   ├── tailwind.config.js
│   ├── postcss.config.js
│   ├── .env.example
│   └── src/
│       ├── assets/
│       ├── components/
│       ├── context/
│       ├── hooks/
│       ├── layouts/
│       ├── pages/
│       │   ├── AuthCallback.jsx
│       │   ├── Login.jsx
│       │   ├── MerchantDashboard.jsx
│       │   ├── CustomerDashboard.jsx
│       │   └── AdminDashboard.jsx
│       ├── routes/
│       ├── services/
│       ├── styles/
│       ├── __tests__/
│       ├── App.jsx
│       └── main.jsx
├── BACKENED/
│   ├── requirements.txt
│   ├── pytest.ini
│   ├── .env.example
│   ├── run.py
│   ├── config.py
│   ├── migrations/
│   │   └── versions/
│   │       ├── 0001_initial_schema.py
│   │       └── 0002_google_only_auth.py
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
│   └── setup.md
├── .gitignore
└── README.md
```

---

## Prerequisites

- **Python** 3.11+
- **Node.js** 18+ and **npm**
- **Neon PostgreSQL** project ([console.neon.tech](https://console.neon.tech))
- **Google Cloud Console** OAuth 2.0 Web Application Client ID & Secret

---

## Local Setup & Run Commands (Windows PowerShell)

### 1. Configure Environment Files

```powershell
Copy-Item BACKENED\.env.example BACKENED\.env
Copy-Item FRONTENED\.env.example FRONTENED\.env
```

Edit `BACKENED/.env` and set your real Neon `DATABASE_URL`, a strong `SECRET_KEY`, `GOOGLE_CLIENT_ID`, and `GOOGLE_CLIENT_SECRET`.

### 2. Backend Installation, Migration & Run (Terminal 1)

```powershell
cd BACKENED
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Apply migrations (0001_initial_schema -> 0002_google_only_auth)
flask --app run db upgrade

# Provision initial admin and/or team Google email addresses (no passwords)
flask --app run bootstrap-admin --email "admin@gmail.com" --full-name "Kathi Rakesh"
# Or provision all 3 team roles interactively:
flask --app run seed-team

# Start Flask API on http://127.0.0.1:5000
python run.py
```

### 3. Frontend Installation & Run (Terminal 2)

```powershell
cd FRONTENED
npm install
npm run dev
```

Open `http://localhost:5173`.

---

## API Endpoints

| Method | Endpoint | Auth / Role | Purpose |
|---|---|---|---|
| `GET` | `/api/health` | Public | Application and Neon PostgreSQL health check |
| `GET` | `/api/auth/csrf` | Public | Issue/retrieve session-bound CSRF token |
| `GET` | `/api/auth/google/login` | Public | Redirect to Google OIDC with `state`, `nonce`, and PKCE S256 |
| `GET` | `/api/auth/google/callback` | Public | Validate Google callback, auto-onboard `customer` or load existing user, create session |
| `POST` | `/api/auth/logout` | Auth + CSRF | Revoke server-side session, log event, clear cookie |
| `GET` | `/api/auth/me` | Authenticated | Return safe authenticated user fields from PostgreSQL |
| `GET` | `/api/customer/dashboard` | `customer` | Customer workspace summary and verified history |
| `GET` | `/api/customer/payments` | `customer` | Paginated simulated customer payment history |
| `POST` | `/api/customer/verify-qr` | `customer` + CSRF | Verify ECDSA signature, expiry, merchant, and consume nonce |
| `GET` | `/api/merchant/dashboard` | `merchant` | Merchant profile, QR request counts, and recent requests |
| `GET` | `/api/merchant/requests` | `merchant` | Paginated QR requests owned by the merchant |
| `POST` | `/api/merchant/qr-requests` | `merchant` + CSRF | Generate and persist an ECDSA P-256 signed QR payment request |
| `GET` | `/api/admin/overview` | `admin` | Real PostgreSQL counts across users, merchants, alerts, and logs |
| `GET` | `/api/admin/users` | `admin` | Bounded, searchable, paginated user directory |
| `PATCH` | `/api/admin/users/<id>/role` | `admin` + CSRF | Transactional `customer` ↔ `merchant` conversion with audit log & session revocation |
| `GET` | `/api/admin/audit-logs` | `admin` | Paginated PostgreSQL `audit_logs` |
| `GET` | `/api/admin/fraud-alerts` | `admin` | Paginated, filtered `fraud_alerts` |
| `PATCH` | `/api/admin/fraud-alerts/<id>` | `admin` + CSRF | Review/resolve a fraud alert with transactional audit log |
| `GET` | `/api/admin/transactions` | `admin` | Paginated `transactions` |

---

## Test & Build Commands (Windows PowerShell)

### Backend Tests (`pytest`)
```powershell
cd BACKENED
.\.venv\Scripts\pytest.exe -v
```

### Frontend Tests & Production Build
```powershell
cd FRONTENED
npm test
npm run build
```

---

## Security Notes

- **Google-only authentication:** No passwords, password reset, or password registration exist in the UI, API, or database (`password_hash` removed in `0002_google_only_auth`).
- **Identity integrity:** `google_sub` is the primary external identity key. Existing email accounts with a different `google_sub` are rejected safely.
- **Zero-trust provisioning:** Unknown Google accounts receive `ACCOUNT_NOT_PROVISIONED` and cannot access dashboards or APIs. Roles are strictly server-assigned.
- **Token & secret isolation:** OAuth authorization codes, ID tokens, access tokens, and client secrets never leave the backend and are never persisted in `user_sessions` or `login_history`.
- **Session revocation:** `user_sessions` stores SHA-256 session token hashes; logout and account deactivation immediately revoke server-side sessions.
- **CSRF & CORS:** State-changing authenticated endpoints enforce `X-CSRF-Token`, `Origin`/`Referer` validation, and strict `FRONTEND_ORIGIN` CORS allowlisting.

---

## Current Stage & Known Limitations

- **Current stage:** Stage 3 (M1 ECDSA Signed QR Generation, M2 Customer QR Scanning & Verification, M3 Replay Protection & Fraud Alerts, and Application Performance Optimization).
- **Deferred to Stage 4:** Capacitor Android APK packaging and production deployment hardening.
- **Simulation scope:** Payment verification is strictly simulated; no real UPI, bank accounts, or payment gateways are connected.

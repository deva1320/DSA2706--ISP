# SecurePay — Google-Only Authentication, Neon & Deployment Setup Guide

## 1. Google Cloud Console Setup Checklist

1. Open [Google Cloud Console](https://console.cloud.google.com/) and select or create a project.
2. Go to **APIs & Services → OAuth consent screen**:
   - Choose **External** (or **Internal** for Google Workspace).
   - Set **App name** to `SecurePay`, plus user support and developer contact emails.
   - Add scopes: `openid`, `.../auth/userinfo.email`, `.../auth/userinfo.profile`.
   - If using **External** in **Testing** mode, add test Google accounts under **Test users**.
3. Go to **APIs & Services → Credentials → Create Credentials → OAuth client ID**:
   - Application type: **Web application**.
   - **Authorized JavaScript origins**:
     - Local development: `http://localhost:5173`
     - Production (Vercel): `https://securepay-ten.vercel.app`
   - **Authorized redirect URIs**:
     - Local development: `http://localhost:5000/api/auth/google/callback`
     - Production (Vercel same-origin rewrite to Render): `https://securepay-ten.vercel.app/api/auth/google/callback`
4. Copy the **Client ID** and **Client Secret** into `BACKENED/.env` for local development or Render environment settings for production (never commit `.env` or expose secrets to `FRONTENED/`).

---

## 2. Backend & Frontend Environment Variables

### Local Development (`BACKENED/.env` and `FRONTENED/.env`)

```powershell
Copy-Item BACKENED\.env.example BACKENED\.env
Copy-Item FRONTENED\.env.example FRONTENED\.env
```

Required backend variable names ([BACKENED/.env.example](../BACKENED/.env.example)):

```env
FLASK_ENV=development
SECRET_KEY=<generate_with_secrets_token_hex_32>
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST/DBNAME?sslmode=require

GOOGLE_CLIENT_ID=your-google-oauth-client-id
GOOGLE_CLIENT_SECRET=your-google-oauth-client-secret
GOOGLE_REDIRECT_URI=http://localhost:5000/api/auth/google/callback

FRONTEND_ORIGIN=http://localhost:5173
BACKEND_BASE_URL=http://localhost:5000

QR_SIGNING_KEY_ID=sp-ecdsa-p256-v1
QR_SIGNING_KEY_PATH=keys/qr_private_key.pem
QR_SIGNING_PRIVATE_KEY_PEM=
QR_SUPPORTED_CURRENCIES=INR

SESSION_COOKIE_SECURE=false
SESSION_COOKIE_SAMESITE=Lax
```

Generate a random `SECRET_KEY` and ECDSA P-256 keypair in PowerShell:

```powershell
.\BACKENED\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
cd BACKENED
.\.venv\Scripts\flask.exe --app run generate-qr-keys
```

### Production (Render + Vercel Architecture)
- **Render (`BACKENED/`):** Run via `gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 60 run:app` with `FLASK_ENV=production`, `SESSION_COOKIE_SECURE=true`, `SESSION_COOKIE_SAMESITE=Lax`, `FRONTEND_ORIGIN=https://securepay-ten.vercel.app`, `BACKEND_BASE_URL=https://securepay-ten.vercel.app`, `GOOGLE_REDIRECT_URI=https://securepay-ten.vercel.app/api/auth/google/callback`, Neon `DATABASE_URL`, and `QR_SIGNING_PRIVATE_KEY_PEM` + `QR_SIGNING_KEY_ID`. Single-hop `ProxyFix` is enabled when `app.debug` is `False`.
- **Vercel (`FRONTENED/`):** `FRONTENED/vercel.json` rewrites `/api/:path*` to `https://securepay-b7z4.onrender.com/api/:path*` before falling back to `/index.html`. Set `VITE_PUBLIC_APP_URL=https://securepay-ten.vercel.app` and leave `VITE_API_BASE_URL` unset/empty so browser requests remain same-origin.

---

## 3. Database Migrations & Data Safety

Alembic migration chain in `BACKENED/migrations/versions/`:
- `0001_initial_schema`: Initial `users`, `merchants`, `transactions`, `used_nonces`, `fraud_alerts`, `audit_logs`.
- `0002_google_only_auth`: Adds `google_sub`, `username`, `profile_picture`, `auth_provider` (`'google'`), `email_verified`, `last_login_at`, `login_count`; drops `password_hash`; creates `user_sessions` (SHA-256 token hashes) and `login_history`.
- `0003_stage3_qr_security`: Adds ECDSA QR key metadata and composite performance indexes (`transactions`, `fraud_alerts`).
- `0004_stage4_pay_notifications`: Adds two-step payment lifecycle fields (`challenge_token_hash`, `challenge_expires_at`, `completed_at`, `cancelled_at`, `customer_hidden_at`), updated transaction status constraint (`pending`, `verified`, `completed`, `cancelled`, `expired`, `failed`, `flagged`), `notifications`, and transactional `notification_outbox`.

Apply migrations to Neon PostgreSQL (or an isolated local PostgreSQL test DB):

```powershell
cd BACKENED
.\.venv\Scripts\flask.exe --app run db upgrade
```

Inspect generated SQL offline:

```powershell
$env:FLASK_ENV='testing'
.\.venv\Scripts\flask.exe --app run db upgrade --sql
```

---

## 4. Account Onboarding & Role Provisioning (Passwordless)

- **Customer automatic onboarding:** Verified Google Sign-In accounts without an existing record are automatically onboarded with role `customer` (never `merchant` or `admin`).
- **Role preservation & account integrity:** Existing `merchant` and `admin` roles are preserved across logins and bound immutably to `google_sub`. Inactive accounts remain blocked (`ACCOUNT_INACTIVE`).
- **CLI provisioning & promotion:**

```powershell
cd BACKENED
# Bootstrap an initial admin account
.\.venv\Scripts\flask.exe --app run bootstrap-admin --email "admin@gmail.com" --full-name "Admin User"

# Pre-provision an account with a specific role (customer, merchant, or admin)
.\.venv\Scripts\flask.exe --app run provision-user --email "merchant@gmail.com" --role merchant --full-name "Merchant User"

# Promote an existing account to admin safely (preserves google_sub, logs audit_logs)
.\.venv\Scripts\flask.exe --app run promote-admin --email "user@gmail.com"

# Deactivate user and revoke all active server-side sessions
.\.venv\Scripts\flask.exe --app run deactivate-user --email "user@gmail.com"
```

Admins can also convert active accounts between `customer` and `merchant` in `/admin/users` (transactional with audit log and automatic revocation of the target user's active sessions).

---

## 5. Audit Logs, Login History & Durable Notifications

- `login_history`: Records authentication-lifecycle events (`login_success`, `login_failure`, `logout`, `session_revoked`) with sanitized `failure_code` values and no OAuth codes/tokens.
- `audit_logs`: Records administrative and payment-lifecycle events (`user.*`, `merchant.qr_created`, `merchant.qr_cancelled`, `merchant.profile_updated`, `customer.qr_verified`, `customer.payment_completed`, `customer.payment_cancelled`, `customer.payment_hidden_from_view`, `fraud_alert.*`).
- `notification_outbox` + `notifications`: Payment completions and cancellations stage outbox events atomically within the transaction commit and flush recipient-and-role-scoped notifications idempotently.

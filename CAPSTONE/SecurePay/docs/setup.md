# SecurePay — Google-Only Authentication & Neon Setup Guide

## 1. Google Cloud Console Setup Checklist

1. Open [Google Cloud Console](https://console.cloud.google.com/) and select or create a project.
2. Go to **APIs & Services → OAuth consent screen**:
   - Choose **External** (or **Internal** for Google Workspace).
   - Set **App name** to `SecurePay`, plus your user support and developer contact emails.
   - Add scopes: `openid`, `.../auth/userinfo.email`, `.../auth/userinfo.profile`.
   - If using **External** in **Testing** mode, add the provisioned Google emails under **Test users**.
3. Go to **APIs & Services → Credentials → Create Credentials → OAuth client ID**:
   - Application type: **Web application**.
   - **Authorized JavaScript origins**:
     - Local development: `http://localhost:5173`
     - Production: add your deployed HTTPS frontend origin.
   - **Authorized redirect URIs**:
     - Local development: `http://localhost:5000/api/auth/google/callback`
     - Production: add your deployed HTTPS backend callback URL (`https://<your-backend-domain>/api/auth/google/callback`).
4. Copy the **Client ID** and **Client Secret** into `BACKENED/.env` (never commit `.env` or expose secrets to `FRONTENED/`).

---

## 2. Backend Environment Variables (`BACKENED/.env`)

```powershell
Copy-Item BACKENED\.env.example BACKENED\.env
```

Required variables:

```env
FLASK_ENV=development
SECRET_KEY=<generate_with_secrets_token_hex_32>
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST/DBNAME?sslmode=require

GOOGLE_CLIENT_ID=your-google-oauth-client-id
GOOGLE_CLIENT_SECRET=your-google-oauth-client-secret
GOOGLE_REDIRECT_URI=http://localhost:5000/api/auth/google/callback

FRONTEND_ORIGIN=http://localhost:5173
BACKEND_BASE_URL=http://localhost:5000

SESSION_COOKIE_SECURE=false
SESSION_COOKIE_SAMESITE=Lax
```

Generate a random `SECRET_KEY` in PowerShell:

```powershell
.\BACKENED\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
```

---

## 3. Database Migrations & Data Safety

Migration revisions:
- `0001_initial_schema`: Initial `users`, `merchants`, `transactions`, `used_nonces`, `fraud_alerts`, `audit_logs`.
- `0002_google_only_auth`:
  - Adds `google_sub`, `username`, `profile_picture`, `auth_provider` (`'google'`), `email_verified`, `last_login_at`, `login_count` to `users` and drops `password_hash`.
  - Creates `user_sessions` (stores SHA-256 hash of opaque session token, `expires_at`, `revoked_at`, `logout_at`, `last_seen_at`, and truncated `ip_address`/`user_agent`).
  - Creates `login_history` (`login_success`, `login_failure`, `logout`, `session_revoked`, `provider='google'`, `failure_code`).
  - **Data safety guard:** Before dropping `password_hash`, `0002_google_only_auth` checks `SELECT count(*) FROM users WHERE password_hash IS NOT NULL` during online upgrades and aborts if legacy password rows exist, preventing silent deletion or fabricated `google_sub` values.

Apply migrations to Neon PostgreSQL:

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

## 4. Account Provisioning (Passwordless)

Google Sign-In alone does **not** grant access or roles. Unknown Google accounts are rejected with `ACCOUNT_NOT_PROVISIONED`.

### One-Time Admin Bootstrap
```powershell
cd BACKENED
.\.venv\Scripts\flask.exe --app run bootstrap-admin --email "admin@gmail.com" --full-name "Kathi Rakesh"
```

### Pre-Provision Individual Users
```powershell
.\.venv\Scripts\flask.exe --app run provision-user --email "merchant@gmail.com" --role merchant --full-name "Voluvoju Deva Chary"
```

### Team Provisioning (`seed-team`)
Reads `TEAM_MERCHANT_EMAIL`, `TEAM_CUSTOMER_EMAIL`, and `TEAM_ADMIN_EMAIL` (or prompts for emails without passwords):
```powershell
.\.venv\Scripts\flask.exe --app run seed-team
```

### Deactivate User & Revoke All Sessions
```powershell
.\.venv\Scripts\flask.exe --app run deactivate-user --email "user@gmail.com"
```

### Promote Existing User to Admin (Preserves `google_sub` & Audit Logs)
```powershell
.\.venv\Scripts\flask.exe --app run promote-admin --email "user@gmail.com"
```

### Optional Server-Side Allowlist Env Var
You may also specify `GOOGLE_PROVISIONED_ACCOUNTS` in `BACKENED/.env` as JSON:
```env
GOOGLE_PROVISIONED_ACCOUNTS={"merchant@gmail.com":"merchant","customer@gmail.com":"customer"}
```

---

## 5. Audit vs. Login History Distinction
- `login_history` records authentication-lifecycle events (`login_success`, `login_failure`, `logout`, `session_revoked`) with safe `failure_code` values and no OAuth codes/tokens.
- `audit_logs` records broader application/administrative actions (`user.provisioned_cli`, `user.google_account_linked`, `user.deactivated`, `user.email_synced_from_google`, and future transaction/fraud events).

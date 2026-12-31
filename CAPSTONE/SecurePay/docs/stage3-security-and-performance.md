# SecurePay — Stage 3 Security Architecture & Performance Guide

## 1. Architecture & Request Lifecycle

Stage 3 completes the core QR payment verification pipeline on top of the Stage 1/2 foundation:

1. **M1 — Signed QR Generation (`Merchant`):**
   - `POST /api/merchant/qr-requests` (`@roles_required("merchant")` + CSRF + Origin checks) validates amount, supported currency (`INR`), bounded expiry (`1–30` mins), and description (`<= 140` chars).
   - Resolves the authenticated user's `Merchant` profile from PostgreSQL (never trusting client-supplied merchant IDs).
   - Builds a canonical payload (`ver=1`) and signs it using **ECDSA NIST P-256 (`secp256r1`) + SHA-256**.
   - Persists the `Transaction` (`status="pending"`) and `AuditLog` (`merchant.qr_created`) atomically.
2. **M2 — QR Scanning & Authoritative Verification (`Customer`):**
   - `CustomerScanQR` decodes QR payloads in-browser via `jsQR` (camera stream requested only on user click; tracks stopped on unmount/completion, or image upload fallback).
   - `POST /api/customer/verify-qr` (`@roles_required("customer")` + CSRF + Origin checks) parses and verifies the canonical JSON structure, ECDSA signature (via `kid` key registry), trusted merchant status, stored transaction match, expiry, and single-use nonce consumption.
3. **M3 — Replay Protection & Fraud Detection (`PostgreSQL` + `Admin`):**
   - Consumes the nonce atomically by inserting into `used_nonces` (`UNIQUE` constraint on `nonce` and `transaction_id`), updating `transactions` (`status="verified"`, `customer_id`, `verified_at`), and logging `customer.qr_verified` in one transaction.
   - Concurrent verification attempts hit PostgreSQL's unique constraint (`IntegrityError`), rolling back cleanly and recording a `replay_attack` fraud alert (`409 REPLAY_DETECTED`).

---

### 2. Canonical Signed QR Payload Specification (`ver = 1`)

The QR code encodes a compact JSON envelope `{"p": <payload>, "s": "<base64url DER ECDSA signature>"}`:

| Key | Type | Description |
|---|---|---|
| `ver` | `int` (`1`) | Payload schema version |
| `rid` | `str` (`uuid4` hex) | Unique immutable `request_id` |
| `mid` | `str` | Immutable `merchant_code` |
| `amt` | `int` | Amount in integer minor units (paise for INR; avoids float rounding) |
| `cur` | `str` | 3-letter ISO currency from configured `QR_SUPPORTED_CURRENCIES` |
| `iat` | `int` | UTC epoch seconds issued timestamp |
| `exp` | `int` | UTC epoch seconds expiry timestamp (`exp > iat`) |
| `non` | `str` | 32-byte URL-safe cryptographic nonce (`secrets.token_urlsafe(32)`) |
| `kid` | `str` | Signing key identifier for key rotation (`QR_SIGNING_KEY_ID`) |
| `desc` | `str` | Bounded optional description (`0–140` chars) |

**Canonical bytes for signing and verification:**
```python
json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
```
Missing fields, extra keys, booleans in integer slots, non-finite JSON constants (`NaN`/`Infinity`), and payloads exceeding `4096` bytes are rejected.

---

### 3. ECDSA Key Management Setup (Windows PowerShell)

Never commit `.pem` files or private keys to Git (`.gitignore` excludes `*.pem` and `*.key`).

1. Generate a persistent NIST P-256 keypair inside `BACKENED/keys/`:
   ```powershell
   cd BACKENED
   .\.venv\Scripts\flask.exe --app run generate-qr-keys
   ```
2. Configure `BACKENED/.env`:
   ```env
   QR_SIGNING_KEY_ID=sp-ecdsa-p256-v1
   QR_SIGNING_KEY_PATH=keys/qr_private_key.pem
   QR_SUPPORTED_CURRENCIES=INR
   ```
3. **Key rotation:** Add historical public keys in `QR_LEGACY_PUBLIC_KEYS_JSON` (`{"old-key-id":"-----BEGIN PUBLIC KEY-----\n..."}`) and update `QR_SIGNING_KEY_ID` + `QR_SIGNING_KEY_PATH`.

---

### 4. Fraud Detection Rules & Alert Lifecycle

| Trigger | `alert_type` | `severity` |
|---|---|---|
| Signature mismatch or unknown `kid` | `invalid_signature` | `high` |
| Signed fields differ from stored DB transaction | `payload_mismatch` | `critical` |
| Valid QR presented after `expires_at` | `expired_qr` | `low` |
| Duplicate / concurrent consumption of same nonce | `replay_attack` | `critical` |
| Unknown or inactive merchant account | `untrusted_merchant` | `high` |
| Oversized, invalid JSON, or unsupported version | `malformed_qr` | `medium` |
| 5+ failed verifications by same user within 5 minutes | `repeated_failed_verifications` | `critical` |

Admins inspect alerts on `/admin/fraud-alerts` (bounded pagination + server-side filters for status, severity, alert type, and date range) and transition alerts (`open` → `reviewed` / `resolved` / `dismissed`) with atomic `audit_logs` entries.

---

### 5. Performance Profiling & Optimizations

- **Backend SQL optimization (measured on live Neon PostgreSQL):**
  - `get_admin_overview_stats()`: Reduced from **9 sequential queries (`2867.4 ms` baseline)** to **1 scalar-subselect query** (`p50 = 311.9 ms`, `p95 = 346.0 ms`, `n = 5` samples).
  - `WARM_HEALTH` (`n = 5`, 1 query): `p50 = 385.9 ms`, `p95 = 1028.0 ms` (Neon cold wake-up `FIRST_HEALTH_MS = 5489.2 ms`).
  - `list_users_paginated()` (`n = 5`, 2 queries): `p50 = 639.9 ms`, `p95 = 857.5 ms`.
- **Composite indexes (`0003_stage3_qr_security`):** Added `ix_transactions_merchant_created`, `ix_transactions_customer_verified`, `ix_fraud_alerts_status_created`, and `ix_fraud_alerts_user_created`.
- **Frontend code splitting & caching:** Route-level `React.lazy` + `<Suspense fallback={<PageSkeleton />}>` reduced the initial main JS chunk from `252.57 KB` (Stage 2) to `204.20 KB` (Stage 3, despite adding `qrcode` + `jsqr`), with `15s` session-scoped GET caching, in-flight GET deduplication, `AbortController` cleanup, and sidebar hover prefetching.


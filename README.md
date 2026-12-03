# DOC-SECURE

An encrypted QR document-request system for the University of the Assumption. This repository is arranged into separate `frontend/` and `backend/` folders so the student app, staff workspaces, API, and cryptography code are easy to locate.

## Repository map

```text
frontend/
  index.html                 Portal entry page
  login/ and register/       Unified sign-in and student registration
  student-dashboard/        Student request and status dashboard
  cashier-portal/            Receipt and OR review dashboard
  registrar-portal/          Request decision, QR scan, claim, audit dashboard
  js/auth.js                 Account forms and sign-in routing
  js/app.js                  Dashboard navigation and workflow UI
  js/crypto.js               Browser AES-256-GCM envelope helper
  styles.css                 Shared responsive design system
scripts/serve-frontend.cjs  Local static frontend server
backend/
  api/main.py                FastAPI auth, request, review and fulfillment routes
  api/crypto_bridge.py       Python AES-256-GCM envelope helper
  java/.../CryptoService.java Java AES-256-GCM service example
  schema.sql                 Postgres account setup and migration
  seed_staff.py              Cashier and registrar provisioning
  requirements.txt           Python dependencies
  start.ps1                  Local backend launcher
```

## Run locally on Windows

Open two PowerShell terminals from the repository folder.

Terminal 1:

```powershell
node .\scripts\serve-frontend.cjs
```

Terminal 2:

```powershell
Set-Location .\backend
.\start.ps1
```

Open `http://localhost:8080`. The frontend forwards same-origin API requests to `http://127.0.0.1:8001`. `uv` downloads the packages listed in `backend/requirements.txt` on first start. QR camera access requires localhost or HTTPS; the QR renderer and camera scanner load from public CDNs.

## Demo accounts

The local backend seeds these sample identities into its SQLite database on first start:

| Role | ID | Password |
|---|---|---|
| Student | `2024-01842` | `StudentDemo!2026` |
| Student | `2024-01843` | `StudentDemo!2026` |
| Cashier | `CASHIER-ADMIN` | `CASHIER-PASS` |
| Registrar | `REGISTRAR-ADMIN` | `REGISTRAR-PASS` |

These are public demo credentials, not real UA accounts. Passwords are stored as salted scrypt hashes. Do not reuse them or expose the demo backend as a production login service.

## Seven-stage document workflow

1. **Authentication:** one sign-in routes students, cashiers, and registrars to their dashboards. FastAPI checks the account role on each protected request.
2. **Checklist:** students choose Copy of Grades, Transcript of Records, and/or Certificate of Enrollment. Students must accept the digital undertaking before submitting or resubmitting a request.
3. **Payment:** students upload a PNG/JPEG/WebP payment screenshot and enter the Official Receipt (OR) reference. Requests wait in the cashier review queue.
4. **Verification and decision:** cashiers verify proof and OR details; registrars inspect the request and approve or reject it with a reason.
5. **Encrypted QR:** only approved requests can receive an AES-256-GCM encrypted QR containing request/document IDs, paper quantities, OR reference, undertaking state, timestamp, and a random nonce. Students can reopen and download the same QR until it is scanned or the request is claimed. Students also receive a matching one-time backup code for registrar entry if camera scanning fails.
6. **Counter validation:** the registrar scanner checks the GCM authentication tag, current request binding, and single-use nonce.
7. **Fulfillment:** after a successful scan, the registrar confirms physical handover and marks the request claimed. Workflow events are written to an append-only SQLite audit table.

The document fees currently displayed are sample values for the demo, not official UA rates.
Students can select paper quantities for each document, up to 10 papers total per request. The displayed sample fee is charged per paper and the total updates as quantities change.

## Deploy on Vercel with Neon

Use the **Services** framework preset with the existing root Vercel configuration. The static frontend and FastAPI use the same browser origin. Set the runtime variables below in Vercel. For local database setup, copy the backend .env.example to backend/.env and fill in the values, or set them in the shell. Environment variables already set in the shell take precedence.

| Variable | Value |
|---|---|
| DATABASE_URL | Neon Postgres connection string |
| JWT_SECRET | Random session signing secret of at least 32 characters. An existing PORTAL_SESSION_SECRET also works. |
| PORTAL_AES256_KEY_B64 | Base64 encoding of exactly 32 random bytes for document QR encryption |
| APP_ENV | production |

From the backend directory, apply the account schema and seed the staff accounts. The seed command uses the same schema and migrations as API startup. Set CASHIER_PASSWORD and REGISTRAR_PASSWORD to distinct secrets of 10–200 characters in backend/.env or the shell.

```powershell
uv run --with-requirements requirements.txt python seed_staff.py
```

The staff accounts sign in as `CASHIER-ADMIN` and `REGISTRAR-ADMIN`. Vercel uses the staff passwords configured in its Production environment. To provision staff directly on Vercel, add both password variables to the Production environment and redeploy. The API creates any missing staff accounts on startup. To rotate both existing passwords, update both secret values, set STAFF_PASSWORD_REVISION to a positive integer higher than the previous revision, and redeploy.

Self-registration creates a student-only account and a self-reported profile. It cannot claim an existing profile by entering its student number. Verify student identities through a university-controlled process before connecting this deployment to official student records. New Postgres databases start without the local demo identities, and production blocks sign-in for demo identifiers carried over from older deployments.

The API issues a signed, 30-minute HttpOnly session cookie with Secure enabled in production. The browser checks that session before displaying a role workspace, and the backend separately enforces role and ownership checks for the underlying data. The existing AES-256-GCM document QR workflow keeps its encryption key server-side.

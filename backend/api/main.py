"""DOC-SECURE demo API for encrypted document requests.

This local capstone demo uses SQLite and sample accounts. Replace demo identities,
payment review, storage, and session policies before connecting real university data.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from cryptography.exceptions import InvalidTag
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Cookie, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .crypto_bridge import decrypt_json, encrypt_json

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # PostgreSQL is only needed by hosted deployments.
    psycopg = None
    dict_row = None

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
ON_VERCEL = any(os.environ.get(name) for name in ("VERCEL", "VERCEL_ENV", "VERCEL_URL"))
RUNTIME_DIR = Path("/tmp/docsecure") if ON_VERCEL else ROOT
DATABASE = Path(os.environ.get("PORTAL_DATABASE", RUNTIME_DIR / "portal_demo.sqlite3"))
UPLOADS = Path(os.environ.get("PORTAL_UPLOADS", RUNTIME_DIR / "private_uploads"))
DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or os.environ.get("POSTGRES_PRISMA_URL", "")
USE_POSTGRES = bool(DATABASE_URL)
INTEGRITY_ERRORS = (sqlite3.IntegrityError, psycopg.IntegrityError) if USE_POSTGRES and psycopg else (sqlite3.IntegrityError,)
if ON_VERCEL and not USE_POSTGRES:
    raise RuntimeError("Connect a persistent Postgres database to Vercel before serving requests")
if USE_POSTGRES and psycopg is None:
    raise RuntimeError("Install psycopg to connect to the configured Postgres database")
APP_ENV = os.environ.get("APP_ENV", "development").lower()
SESSION_SECRET = os.environ.get("JWT_SECRET") or os.environ.get("PORTAL_SESSION_SECRET", "")
if (APP_ENV == "production" or ON_VERCEL) and len(SESSION_SECRET) < 32:
    raise RuntimeError("Set JWT_SECRET to a random secret of at least 32 characters")
if len(SESSION_SECRET) < 32:
    SESSION_SECRET = secrets.token_urlsafe(48)

PRODUCTION = APP_ENV == "production" or ON_VERCEL
PORTALS = {"student": "/student-dashboard", "cashier": "/cashier-portal", "registrar": "/registrar-portal"}
PROGRAM_GROUPS = {
    "College of Accountancy": ("BS Accountancy", "BS Accounting Information System"),
    "College of Engineering and Architecture": (
        "BS Civil Engineering", "BS Computer Engineering", "BS Industrial Engineering", "BS Architecture",
    ),
    "College of Information Technology": ("BS Information Technology",),
    "College of Nursing and Pharmacy": ("BS Nursing", "BS Pharmacy"),
    "School of Arts and Sciences": (
        "AB Communication", "BS Criminology", "BS Psychology", "Bachelor in Human Services",
    ),
    "School of Business": ("BSBA Marketing Management", "BSBA Operations Management"),
    "Hospitality and Tourism": ("BS Hospitality Management", "BS Tourism Management"),
    "School of Education": (
        "Bachelor of Elementary Education", "Bachelor of Secondary Education", "Values Education",
    ),
    "Library and Information Science": ("Bachelor of Library and Information Science",),
}
PROGRAMS = {program for programs in PROGRAM_GROUPS.values() for program in programs}
YEAR_LEVELS = {"1st Year", "2nd Year", "3rd Year", "4th Year", "Alumni"}
SESSION_COOKIE = "docsecure_session"
SESSION_SECONDS = 1800

DEMO_KEY = base64.b64encode(hashlib.sha256(b"DOC-SECURE local demo AES key only").digest()).decode("ascii")
if (APP_ENV == "production" or ON_VERCEL) and not os.environ.get("PORTAL_AES256_KEY_B64"):
    raise RuntimeError("Set PORTAL_AES256_KEY_B64 in production")
try:
    AES_KEY = base64.b64decode(os.environ.get("PORTAL_AES256_KEY_B64", DEMO_KEY), validate=True)
except ValueError as exc:
    raise RuntimeError("PORTAL_AES256_KEY_B64 must be valid base64") from exc
if len(AES_KEY) != 32:
    raise RuntimeError("PORTAL_AES256_KEY_B64 must decode to exactly 32 bytes")

AAD = b"ua-doc-secure-document-request-v1"
UNDERTAKING_VERSION = "ua-doc-undertaking-v1"
DEMO_USERS = [
    {"role": "student", "identifier": "2024-01842", "password": "StudentDemo!2026", "name": "Maya Santos", "pin": None, "token": None},
    {"role": "student", "identifier": "2024-01843", "password": "StudentDemo!2026", "name": "Jordan Cruz", "pin": None, "token": None},
    {"role": "cashier", "identifier": "EMP-00421", "password": "CashierDemo!2026", "name": "Jordan Reyes", "pin": "4821", "token": None},
    {"role": "registrar", "identifier": "REG-00158", "password": "RegistrarDemo!2026", "name": "Alex Morgan", "pin": None, "token": "REG-UA-7319"},
]
DEMO_IDENTIFIERS = {user["identifier"] for user in DEMO_USERS}
STAFF_ACCOUNTS = (
    ("CASHIER-ADMIN", "cashier", "School Cashier", "CASHIER_PASSWORD", "CASHIER-PASS"),
    ("REGISTRAR-ADMIN", "registrar", "School Registrar", "REGISTRAR_PASSWORD", "REGISTRAR-PASS"),
)
LOCAL_STAFF = [
    {"identifier": identifier, "role": role, "name": name, "password": demo_password, "pin": None, "token": None}
    for identifier, role, name, _, demo_password in STAFF_ACCOUNTS
]
PUBLIC_STAFF_PASSWORDS = {account["identifier"]: account["password"] for account in LOCAL_STAFF}
DOCUMENTS = {
    "GRADES": {"id": "GRADES", "name": "Copy of Grades", "fee": 150.0, "prerequisite": "Active student record"},
    "TOR": {"id": "TOR", "name": "Transcript of Records", "fee": 500.0, "prerequisite": "Library and financial clearance"},
    "COE": {"id": "COE", "name": "Certificate of Enrollment", "fee": 100.0, "prerequisite": "Current enrollment"},
}
MAX_PAPERS_PER_REQUEST = 10
SAMPLE_STUDENT = {
    "student_id": "2024-01842",
    "name": "Maya Santos",
    "program": "BS Computer Science · Year 2",
    "email": "maya.santos@ua.example",
    "enrollment_status": "Enrolled",
    "balance_cents": 1845000,
    "units": 21,
}
SECOND_SAMPLE_STUDENT = {
    "student_id": "2024-01843", "name": "Jordan Cruz",
    "program": "BS Information Technology · Year 2",
    "email": "jordan.cruz@ua.example", "enrollment_status": "Enrolled",
    "balance_cents": 0, "units": 18,
}

app = FastAPI(title="DOC-SECURE Document Request API", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8080", "http://127.0.0.1:8080"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


class PostgresConnection:
    def __init__(self, connection: Any):
        self.connection = connection

    def execute(self, statement: str, parameters: tuple[Any, ...] = ()):
        return self.connection.execute(statement.replace("?", "%s"), parameters)


@contextmanager
def database() -> Iterator[Any]:
    if USE_POSTGRES:
        connection = psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=10)
        wrapped = PostgresConnection(connection)
    else:
        connection = sqlite3.connect(DATABASE, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        wrapped = connection
    try:
        yield wrapped
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def password_hash(password: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return salt, digest


def audit(connection: sqlite3.Connection, actor_id: str, actor_role: str, action: str,
          target_type: str, target_id: str, details: dict[str, Any] | None = None) -> None:
    connection.execute(
        "INSERT INTO audit_log (actor_id, actor_role, action, target_type, target_id, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (actor_id, actor_role, action, target_type, target_id,
         json.dumps(details or {}, separators=(",", ":")), now_iso()),
    )


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def provision_staff_accounts(revision: int = 0) -> None:
    accounts = [
        (identifier, role, name, os.environ.get(env_key, ""))
        for identifier, role, name, env_key, _ in STAFF_ACCOUNTS
    ]
    passwords = [password for _, _, _, password in accounts]
    if any(not 10 <= len(password) <= 200 for password in passwords) or len(set(passwords)) != len(accounts):
        raise ValueError("Set distinct CASHIER_PASSWORD and REGISTRAR_PASSWORD values of 10–200 characters.")

    with database() as connection:
        for identifier, role, name, password in accounts:
            existing = connection.execute(
                "SELECT role, staff_password_revision FROM users WHERE identifier=?", (identifier,),
            ).fetchone()
            if existing:
                if existing["role"] != role:
                    raise ValueError(f"Staff username {identifier} is already in use.")
                if existing["staff_password_revision"] >= revision:
                    continue
            salt, digest = password_hash(password)
            connection.execute(
                """INSERT INTO users
                (identifier, role, name, password_salt, password_digest, created_at, staff_password_revision)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (identifier) DO UPDATE SET
                    password_salt = excluded.password_salt,
                    password_digest = excluded.password_digest,
                    staff_password_revision = excluded.staff_password_revision
                WHERE users.role = excluded.role
                    AND users.staff_password_revision < excluded.staff_password_revision""",
                (identifier, role, name, salt, digest, now_iso(), revision),
            )


def init_database() -> None:
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    UPLOADS.mkdir(parents=True, exist_ok=True)
    if USE_POSTGRES:
        with database() as connection:
            connection.connection.execute((ROOT / "schema.sql").read_text(encoding="utf-8"))
            statements = [
                """CREATE TABLE IF NOT EXISTS students (
                    student_id TEXT PRIMARY KEY, name TEXT NOT NULL, program TEXT NOT NULL,
                    email TEXT NOT NULL, enrollment_status TEXT NOT NULL,
                    balance_cents INTEGER NOT NULL, units INTEGER NOT NULL,
                    holds_json TEXT NOT NULL DEFAULT '[]')""",
                """CREATE TABLE IF NOT EXISTS document_requests (
                    id TEXT PRIMARY KEY, student_id TEXT NOT NULL REFERENCES students(student_id),
                    document_ids_json TEXT NOT NULL, document_quantities_json TEXT NOT NULL DEFAULT '{}',
                    amount_cents INTEGER NOT NULL, or_number TEXT NOT NULL UNIQUE,
                    undertaking_signed INTEGER NOT NULL, undertaking_version TEXT NOT NULL,
                    proof_filename TEXT NOT NULL, proof_mime TEXT NOT NULL, proof_path TEXT NOT NULL,
                    proof_data BYTEA, status TEXT NOT NULL, rejection_stage TEXT, rejection_reason TEXT,
                    payment_verified_by TEXT, payment_verified_at TEXT, reviewed_by TEXT, reviewed_at TEXT,
                    qr_nonce_hash TEXT, qr_expires_at BIGINT, qr_used_at TEXT,
                    backup_code_hash TEXT, backup_code_expires_at BIGINT, backup_code_used_at TEXT,
                    counter_verified_by TEXT, counter_verified_at TEXT, claimed_by TEXT, claimed_at TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS audit_log (
                    id BIGSERIAL PRIMARY KEY, actor_id TEXT NOT NULL, actor_role TEXT NOT NULL,
                    action TEXT NOT NULL, target_type TEXT NOT NULL, target_id TEXT NOT NULL,
                    details_json TEXT NOT NULL, created_at TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS counter_code_attempts (
                    id BIGSERIAL PRIMARY KEY, actor_id TEXT NOT NULL, attempted_at BIGINT NOT NULL)""",
                "CREATE INDEX IF NOT EXISTS idx_requests_student_created ON document_requests(student_id, created_at DESC)",
                "CREATE INDEX IF NOT EXISTS idx_requests_status_created ON document_requests(status, created_at DESC)",
                "ALTER TABLE students ADD COLUMN IF NOT EXISTS holds_json TEXT NOT NULL DEFAULT '[]'",
                "ALTER TABLE document_requests ADD COLUMN IF NOT EXISTS document_quantities_json TEXT NOT NULL DEFAULT '{}'",
                "ALTER TABLE document_requests ADD COLUMN IF NOT EXISTS qr_download TEXT",
                "ALTER TABLE document_requests ADD COLUMN IF NOT EXISTS backup_code_hash TEXT",
                "ALTER TABLE document_requests ADD COLUMN IF NOT EXISTS backup_code_expires_at BIGINT",
                "ALTER TABLE document_requests ADD COLUMN IF NOT EXISTS backup_code_used_at TEXT",
                "ALTER TABLE document_requests ADD COLUMN IF NOT EXISTS proof_data BYTEA",
            ]
            for statement in statements:
                connection.execute(statement)
            connection.execute("""CREATE OR REPLACE FUNCTION docsecure_audit_log_immutable()
                RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'Audit log is append-only'; END; $$ LANGUAGE plpgsql""")
            connection.execute("""DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'audit_log_no_update') THEN
                  CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log FOR EACH ROW EXECUTE FUNCTION docsecure_audit_log_immutable();
                END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'audit_log_no_delete') THEN
                  CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log FOR EACH ROW EXECUTE FUNCTION docsecure_audit_log_immutable();
                END IF;
                END $$""")
        return
    with database() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
              identifier TEXT PRIMARY KEY, role TEXT NOT NULL, name TEXT NOT NULL,
              password_salt BLOB NOT NULL, password_digest BLOB NOT NULL,
              pin_digest BLOB, token_digest BLOB
            );
            CREATE TABLE IF NOT EXISTS students (
              student_id TEXT PRIMARY KEY, name TEXT NOT NULL, program TEXT NOT NULL,
              email TEXT NOT NULL, enrollment_status TEXT NOT NULL,
              balance_cents INTEGER NOT NULL, units INTEGER NOT NULL, holds_json TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS document_requests (
              id TEXT PRIMARY KEY, student_id TEXT NOT NULL REFERENCES students(student_id),
              document_ids_json TEXT NOT NULL, document_quantities_json TEXT NOT NULL DEFAULT '{}', amount_cents INTEGER NOT NULL,
              or_number TEXT NOT NULL UNIQUE, undertaking_signed INTEGER NOT NULL,
              undertaking_version TEXT NOT NULL, proof_filename TEXT NOT NULL,
              proof_mime TEXT NOT NULL, proof_path TEXT NOT NULL, proof_data BLOB,
              status TEXT NOT NULL, rejection_stage TEXT, rejection_reason TEXT,
              payment_verified_by TEXT, payment_verified_at TEXT,
              reviewed_by TEXT, reviewed_at TEXT,
              qr_nonce_hash TEXT, qr_expires_at INTEGER, qr_used_at TEXT,
              backup_code_hash TEXT, backup_code_expires_at INTEGER, backup_code_used_at TEXT,
              counter_verified_by TEXT, counter_verified_at TEXT,
              claimed_by TEXT, claimed_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audit_log (
              id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id TEXT NOT NULL,
              actor_role TEXT NOT NULL, action TEXT NOT NULL,
              target_type TEXT NOT NULL, target_id TEXT NOT NULL,
              details_json TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS audit_log_no_update
              BEFORE UPDATE ON audit_log BEGIN SELECT RAISE(ABORT, 'Audit log is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS audit_log_no_delete
              BEFORE DELETE ON audit_log BEGIN SELECT RAISE(ABORT, 'Audit log is append-only'); END;
            CREATE TABLE IF NOT EXISTS counter_code_attempts (
              id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id TEXT NOT NULL,
              attempted_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_requests_student_created
              ON document_requests(student_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_requests_status_created
              ON document_requests(status, created_at DESC);
            """
        )
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(students)")}
        if "holds_json" not in columns:
            connection.execute("ALTER TABLE students ADD COLUMN holds_json TEXT NOT NULL DEFAULT '[]'")
            connection.execute("UPDATE students SET holds_json = ? WHERE student_id = ?", (json.dumps(["Library clearance pending"]), SAMPLE_STUDENT["student_id"]))
        request_columns = {row["name"] for row in connection.execute("PRAGMA table_info(document_requests)")}
        for name, declaration in (
            ("document_quantities_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("qr_download", "TEXT"),
            ("backup_code_hash", "TEXT"),
            ("backup_code_expires_at", "INTEGER"),
            ("backup_code_used_at", "TEXT"),
            ("proof_data", "BLOB"),
        ):
            if name not in request_columns:
                connection.execute(f"ALTER TABLE document_requests ADD COLUMN {name} {declaration}")
        user_columns = {row["name"] for row in connection.execute("PRAGMA table_info(users)")}
        for column in ("course", "year_level", "created_at"):
            if column not in user_columns:
                connection.execute(f"ALTER TABLE users ADD COLUMN {column} TEXT")
        if "staff_password_revision" not in user_columns:
            connection.execute("ALTER TABLE users ADD COLUMN staff_password_revision INTEGER NOT NULL DEFAULT 0")
        if PRODUCTION:
            return
        for user in DEMO_USERS + LOCAL_STAFF:
            if connection.execute("SELECT 1 FROM users WHERE identifier = ?", (user["identifier"],)).fetchone():
                continue
            salt, digest = password_hash(user["password"])
            pin_digest = hashlib.sha256(user["pin"].encode()).digest() if user["pin"] else None
            token_digest = hashlib.sha256(user["token"].encode()).digest() if user["token"] else None
            connection.execute(
                "INSERT INTO users (identifier, role, name, password_salt, password_digest, pin_digest, token_digest) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user["identifier"], user["role"], user["name"], salt, digest, pin_digest, token_digest),
            )
        connection.execute(
            "INSERT OR IGNORE INTO students (student_id, name, program, email, enrollment_status, balance_cents, units, holds_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (*SAMPLE_STUDENT.values(), json.dumps(["Library clearance pending"])),
        )
        connection.execute(
            "INSERT OR IGNORE INTO students (student_id, name, program, email, enrollment_status, balance_cents, units, holds_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (*SECOND_SAMPLE_STUDENT.values(), json.dumps([])),
        )


init_database()
if ON_VERCEL and os.environ.get("CASHIER_PASSWORD") and os.environ.get("REGISTRAR_PASSWORD"):
    provision_staff_accounts(int(os.environ.get("STAFF_PASSWORD_REVISION") or "0"))


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def session_user(session: str | None = Cookie(default=None, alias=SESSION_COOKIE)) -> dict[str, str]:
    if not session:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    try:
        body, signature = session.split(".", 1)
        expected = b64url(hmac.new(SESSION_SECRET.encode(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            raise ValueError("Invalid session signature")
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if int(payload["exp"]) <= int(time.time()):
            raise ValueError("Session expired")
        identifier, role = str(payload["sub"]), str(payload["role"])
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=401, detail="Your session is invalid or expired.") from exc
    with database() as connection:
        row = connection.execute(
            "SELECT name, role FROM users WHERE identifier=?", (identifier,)
        ).fetchone()
    if not row or row["role"] != role or role not in PORTALS or (PRODUCTION and identifier in DEMO_IDENTIFIERS):
        raise HTTPException(status_code=401, detail="This account is no longer active.")
    return {"identifier": identifier, "role": role, "name": row["name"]}


def require_role(*roles: str):
    def dependency(user: dict[str, str] = Depends(session_user)) -> dict[str, str]:
        if user["role"] not in roles:
            raise HTTPException(status_code=403, detail="Your account does not have access to this action.")
        return user
    return dependency


def sign_session(identifier: str, role: str) -> str:
    payload = {"sub": identifier, "role": role, "exp": int(time.time()) + SESSION_SECONDS}
    body = b64url(json.dumps(payload, separators=(",", ":")).encode())
    signature = b64url(hmac.new(SESSION_SECRET.encode(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{signature}"


class LoginRequest(BaseModel):
    identifier: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class RegistrationRequest(LoginRequest):
    identifier: str = Field(pattern=r"^[0-9]{10}$")
    name: str = Field(min_length=1, max_length=120)
    course: str = Field(max_length=80)
    yearLevel: str = Field(max_length=20)
    password: str = Field(min_length=8, max_length=200)
    confirmPassword: str = Field(max_length=200)


class ProofFields(BaseModel):
    proofFilename: str = Field(min_length=1, max_length=120)
    proofMime: str
    proofBase64: str = Field(min_length=1)


class CreateRequest(ProofFields):
    documentIds: list[str] = Field(min_length=1, max_length=10)
    documentQuantities: dict[str, int] = Field(default_factory=dict)
    orNumber: str = Field(min_length=3, max_length=80)
    undertakingSigned: bool
    undertakingVersion: str | None = None


class ResubmitRequest(ProofFields):
    orNumber: str = Field(min_length=3, max_length=80)
    undertakingSigned: bool
    undertakingVersion: str | None = None


class PaymentReview(BaseModel):
    valid: bool
    reason: str | None = Field(default=None, max_length=300)


class RegistrarDecision(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    reason: str | None = Field(default=None, max_length=500)


class RequestId(BaseModel):
    requestId: str


class EnvelopeRequest(BaseModel):
    envelope: dict[str, Any]


class BackupCodeRequest(BaseModel):
    code: str = Field(min_length=1, max_length=40)


def get_student(student_id: str) -> dict[str, Any]:
    with database() as connection:
        row = connection.execute("SELECT * FROM students WHERE student_id = ?", (student_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Student account was not found.")
    student = dict(row)
    student["holds"] = json.loads(student.pop("holds_json"))
    student["balance"] = student["balance_cents"] / 100
    return student


def decode_proof(filename: str, mime: str, encoded: str) -> tuple[str, Path, bytes]:
    allowed = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
    if mime not in allowed:
        raise HTTPException(status_code=415, detail="Upload a PNG, JPEG, or WebP payment screenshot.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="The payment screenshot upload is invalid.") from exc
    if len(data) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Payment screenshots must be 2 MB or smaller.")
    # Check basic magic bytes to prevent mismatched file extensions and content types.
    signatures = {"image/png": data.startswith(b"\x89PNG\r\n\x1a\n"), "image/jpeg": data.startswith(b"\xff\xd8\xff"), "image/webp": len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"}
    if not signatures[mime]:
        raise HTTPException(status_code=415, detail="The file contents do not match the selected image type.")
    stored_name = f"{uuid.uuid4().hex}{allowed[mime]}"
    target = UPLOADS / stored_name
    if not USE_POSTGRES:
        target.write_bytes(data)
    clean_name = Path(filename).name.replace("\x00", "")[:120] or "payment-proof"
    return clean_name, target, data


def document_names(ids: list[str], quantities: dict[str, int]) -> list[str]:
    return [
        f"{DOCUMENTS[item]['name']} × {quantities.get(item, 1)}"
        for item in ids if item in DOCUMENTS
    ]


def validated_quantities(document_ids: list[str], requested: dict[str, int]) -> dict[str, int]:
    selected = set(document_ids)
    if set(requested) - selected:
        raise HTTPException(status_code=422, detail="Paper counts may only be set for selected documents.")
    quantities = {document_id: requested.get(document_id, 1) for document_id in document_ids}
    if any(type(count) is not int or not 1 <= count <= MAX_PAPERS_PER_REQUEST for count in quantities.values()):
        raise HTTPException(status_code=422, detail=f"Choose between 1 and {MAX_PAPERS_PER_REQUEST} papers for each selected document.")
    if sum(quantities.values()) > MAX_PAPERS_PER_REQUEST:
        raise HTTPException(status_code=422, detail=f"A request can include at most {MAX_PAPERS_PER_REQUEST} papers total.")
    return quantities


def row_with_details(row: sqlite3.Row, include_proof: bool = False) -> dict[str, Any]:
    item = dict(row)
    ids = json.loads(item.pop("document_ids_json"))
    try:
        saved_quantities = json.loads(item.pop("document_quantities_json", "{}") or "{}")
    except (TypeError, json.JSONDecodeError):
        saved_quantities = {}
    quantities = {document_id: int(saved_quantities.get(document_id, 1)) for document_id in ids}
    item["documentIds"] = ids
    item["documentQuantities"] = quantities
    item["documents"] = document_names(ids, quantities)
    item["amount"] = item.pop("amount_cents") / 100
    item["orNumber"] = item.pop("or_number")
    item["undertakingSigned"] = bool(item.pop("undertaking_signed"))
    item["createdAt"] = item.pop("created_at")
    item["updatedAt"] = item.pop("updated_at")
    item["rejectionReason"] = item.pop("rejection_reason")
    item["rejectionStage"] = item.pop("rejection_stage")
    item["studentId"] = item.pop("student_id")
    item["studentName"] = item.pop("student_name", "")
    item["proofFilename"] = item.pop("proof_filename")
    item["proofMime"] = item.pop("proof_mime")
    item["qrAvailable"] = item["status"] == "APPROVED" and item["qr_used_at"] is None
    item.pop("qr_download", None)
    proof_data = item.pop("proof_data", None)
    if include_proof:
        file_path = Path(item.pop("proof_path"))
        if proof_data is not None:
            item["proofDataUrl"] = f"data:{item['proofMime']};base64,{base64.b64encode(bytes(proof_data)).decode('ascii')}"
        elif file_path.exists():
            item["proofDataUrl"] = f"data:{item['proofMime']};base64,{base64.b64encode(file_path.read_bytes()).decode('ascii')}"
    else:
        item.pop("proof_path", None)
    for field in ("payment_verified_by", "payment_verified_at", "reviewed_by", "reviewed_at", "counter_verified_by", "counter_verified_at", "claimed_by", "claimed_at", "qr_nonce_hash", "qr_expires_at", "qr_used_at", "backup_code_hash", "backup_code_expires_at", "backup_code_used_at", "undertaking_version"):
        item.pop(field, None)
    return item


def fetch_requests(where: str, values: tuple[Any, ...], include_proof: bool = False) -> list[dict[str, Any]]:
    with database() as connection:
        rows = connection.execute(
            f"SELECT r.*, s.name AS student_name FROM document_requests r JOIN students s ON s.student_id = r.student_id WHERE {where} ORDER BY r.created_at DESC LIMIT 100",
            values,
        ).fetchall()
    return [row_with_details(row, include_proof) for row in rows]


def get_request(request_id: str) -> dict[str, Any]:
    with database() as connection:
        row = connection.execute(
            "SELECT r.*, s.name AS student_name FROM document_requests r JOIN students s ON s.student_id = r.student_id WHERE r.id = ?",
            (request_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Document request not found.")
    return row_with_details(row)


def add_request(student_id: str, document_ids: list[str], document_quantities: dict[str, int], or_number: str, undertaking: bool,
                undertaking_version: str | None, proof_filename: str, proof_mime: str,
                proof_path: Path, proof_data: bytes, actor: dict[str, str], request_id: str | None = None) -> str:
    request_id = request_id or str(uuid.uuid4())
    total_cents = sum(round(DOCUMENTS[item]["fee"] * 100) * document_quantities[item] for item in document_ids)
    timestamp = now_iso()
    try:
        with database() as connection:
            if request_id:
                existing = connection.execute("SELECT status FROM document_requests WHERE id = ? AND student_id = ?", (request_id, student_id)).fetchone()
                if existing:
                    connection.execute(
                        "UPDATE document_requests SET document_quantities_json=?, amount_cents=?, or_number=?, proof_filename=?, proof_mime=?, proof_path=?, proof_data=?, undertaking_signed=?, undertaking_version=?, status='PENDING_PAYMENT_REVIEW', rejection_stage=NULL, rejection_reason=NULL, payment_verified_by=NULL, payment_verified_at=NULL, reviewed_by=NULL, reviewed_at=NULL, qr_nonce_hash=NULL, qr_expires_at=NULL, qr_used_at=NULL, qr_download=NULL, backup_code_hash=NULL, backup_code_expires_at=NULL, backup_code_used_at=NULL, counter_verified_by=NULL, counter_verified_at=NULL, claimed_by=NULL, claimed_at=NULL, updated_at=? WHERE id=?",
                        (json.dumps(document_quantities, sort_keys=True), total_cents, or_number, proof_filename, proof_mime, str(proof_path), proof_data, int(undertaking), undertaking_version or "", timestamp, request_id),
                    )
                    audit(connection, actor["identifier"], actor["role"], "REQUEST_RESUBMITTED", "document_request", request_id, {"orNumber": or_number})
                    return request_id
            connection.execute(
                "INSERT INTO document_requests (id, student_id, document_ids_json, document_quantities_json, amount_cents, or_number, undertaking_signed, undertaking_version, proof_filename, proof_mime, proof_path, proof_data, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING_PAYMENT_REVIEW', ?, ?)",
                (request_id, student_id, json.dumps(document_ids), json.dumps(document_quantities, sort_keys=True), total_cents, or_number, int(undertaking), undertaking_version or "", proof_filename, proof_mime, str(proof_path), proof_data, timestamp, timestamp),
            )
            audit(connection, actor["identifier"], actor["role"], "REQUEST_SUBMITTED", "document_request", request_id, {"documentIds": document_ids, "documentQuantities": document_quantities, "orNumber": or_number, "amount": total_cents / 100, "undertakingSigned": undertaking})
    except INTEGRITY_ERRORS as exc:
        proof_path.unlink(missing_ok=True)
        raise HTTPException(status_code=409, detail="That Official Receipt number is already attached to a request.") from exc
    return request_id


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "DOC-SECURE Document Request API"}


def signed_in(response: Response, identifier: str, role: str) -> dict[str, str]:
    response.set_cookie(
        SESSION_COOKIE, sign_session(identifier, role), max_age=SESSION_SECONDS,
        httponly=True, secure=PRODUCTION, samesite="lax", path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"role": role, "redirect": PORTALS[role]}


@app.post("/api/auth/login")
def authenticate(body: LoginRequest, response: Response) -> dict[str, str]:
    identifier = body.identifier.strip()
    with database() as connection:
        row = connection.execute(
            "SELECT role, password_salt, password_digest, pin_digest, token_digest FROM users WHERE identifier=?",
            (identifier,),
        ).fetchone()
    _, candidate = password_hash(body.password, row["password_salt"] if row else bytes(16))
    if (
        not row or not hmac.compare_digest(candidate, row["password_digest"])
        or row["role"] not in PORTALS
        or (PRODUCTION and (
            identifier in DEMO_IDENTIFIERS or row["pin_digest"] or row["token_digest"]
            or body.password == PUBLIC_STAFF_PASSWORDS.get(identifier)
        ))
    ):
        raise HTTPException(status_code=401, detail="The student number, username, or password is incorrect.")
    return signed_in(response, identifier, row["role"])


@app.get("/api/auth/programs")
def registration_programs() -> dict[str, tuple[str, ...]]:
    return PROGRAM_GROUPS


@app.post("/api/auth/register", status_code=201)
def register_student(body: RegistrationRequest, response: Response) -> dict[str, str]:
    name = " ".join(body.name.split())
    if not name or body.course not in PROGRAMS or body.yearLevel not in YEAR_LEVELS:
        raise HTTPException(status_code=422, detail="Enter your name and select a valid program and year level.")
    if body.password != body.confirmPassword:
        raise HTTPException(status_code=422, detail="The passwords must match.")
    if body.identifier in DEMO_IDENTIFIERS:
        raise HTTPException(status_code=409, detail="That student number is already in use.")
    salt, digest = password_hash(body.password)
    try:
        with database() as connection:
            connection.execute(
                """INSERT INTO users
                (identifier, role, name, password_salt, password_digest, course, year_level, created_at)
                VALUES (?, 'student', ?, ?, ?, ?, ?, ?)""",
                (body.identifier, name, salt, digest, body.course, body.yearLevel, now_iso()),
            )
            connection.execute(
                """INSERT INTO students
                (student_id, name, program, email, enrollment_status, balance_cents, units)
                VALUES (?, ?, ?, '', 'Self-registered', 0, 0)""",
                (body.identifier, name, f"{body.course} · {body.yearLevel}"),
            )
    except INTEGRITY_ERRORS as exc:
        raise HTTPException(status_code=409, detail="That student number is already in use.") from exc
    return signed_in(response, body.identifier, "student")


@app.post("/api/auth/logout", status_code=204, response_class=Response)
def sign_out() -> Response:
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, secure=PRODUCTION, samesite="lax")
    return response


@app.get("/api/session/me")
def current_session(response: Response, user: dict[str, str] = Depends(session_user)) -> dict[str, str]:
    response.headers["Cache-Control"] = "no-store"
    return {**user, "redirect": PORTALS[user["role"]]}


@app.get("/api/students/me")
def student_profile(user: dict[str, str] = Depends(require_role("student"))) -> dict[str, Any]:
    student = get_student(user["identifier"])
    return {key: student[key] for key in ("student_id", "name", "program", "email", "enrollment_status", "balance", "units", "holds")}


@app.get("/api/students/me/document-options")
def document_options(user: dict[str, str] = Depends(require_role("student"))) -> dict[str, Any]:
    student = get_student(user["identifier"])
    return {
        "documents": list(DOCUMENTS.values()),
        "holds": student["holds"],
        "undertakingRequired": bool(student["holds"]),
        "undertakingVersion": UNDERTAKING_VERSION,
        "undertakingText": "I understand that one or more clearance requirements are still pending. I agree to resolve them and understand that this request remains subject to registrar verification before document release.",
    }


@app.get("/api/students/me/requests")
def student_requests(user: dict[str, str] = Depends(require_role("student"))) -> list[dict[str, Any]]:
    return fetch_requests("r.student_id=?", (user["identifier"],))


@app.post("/api/students/requests")
def create_request(body: CreateRequest, user: dict[str, str] = Depends(require_role("student"))) -> dict[str, Any]:
    document_ids = list(dict.fromkeys(body.documentIds))
    unknown = [item for item in document_ids if item not in DOCUMENTS]
    if unknown:
        raise HTTPException(status_code=422, detail="One or more selected documents are not available.")
    document_quantities = validated_quantities(document_ids, body.documentQuantities)
    student = get_student(user["identifier"])
    if student["holds"] and (not body.undertakingSigned or body.undertakingVersion != UNDERTAKING_VERSION):
        raise HTTPException(status_code=422, detail="Review and accept the digital undertaking before submitting.")
    if not body.orNumber.strip():
        raise HTTPException(status_code=422, detail="Enter the payment Official Receipt number.")
    filename, proof_path, proof_data = decode_proof(body.proofFilename, body.proofMime, body.proofBase64)
    request_id = add_request(user["identifier"], document_ids, document_quantities, body.orNumber.strip(), body.undertakingSigned,
                             body.undertakingVersion, filename, body.proofMime, proof_path, proof_data, user)
    return {"request": get_request(request_id), "message": "Request submitted for cashier payment review."}


@app.post("/api/students/requests/{request_id}/resubmit")
def resubmit_request(request_id: str, body: ResubmitRequest, user: dict[str, str] = Depends(require_role("student"))) -> dict[str, Any]:
    with database() as connection:
        row = connection.execute("SELECT * FROM document_requests WHERE id=? AND student_id=?", (request_id, user["identifier"])).fetchone()
    if not row or row["status"] != "REJECTED":
        raise HTTPException(status_code=409, detail="Only a rejected request can be resubmitted.")
    student = get_student(user["identifier"])
    if student["holds"] and (not body.undertakingSigned or body.undertakingVersion != UNDERTAKING_VERSION):
        raise HTTPException(status_code=422, detail="Review and accept the digital undertaking before resubmitting.")
    filename, proof_path, proof_data = decode_proof(body.proofFilename, body.proofMime, body.proofBase64)
    previous = Path(row["proof_path"])
    ids = json.loads(row["document_ids_json"])
    quantities = json.loads(row["document_quantities_json"] or "{}")
    quantities = {document_id: int(quantities.get(document_id, 1)) for document_id in ids}
    try:
        add_request(user["identifier"], ids, quantities, body.orNumber.strip(), body.undertakingSigned,
                    body.undertakingVersion, filename, body.proofMime, proof_path, proof_data, user, request_id)
    except Exception:
        raise
    previous.unlink(missing_ok=True)
    return {"request": get_request(request_id), "message": "Updated proof submitted for review."}


@app.post("/api/students/requests/{request_id}/qr")
def issue_request_qr(request_id: str, response: Response, user: dict[str, str] = Depends(require_role("student"))) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    with database() as connection:
        # Serialize first issuance so concurrent requests get the same download.
        if not USE_POSTGRES:
            connection.execute("BEGIN IMMEDIATE")
        query = "SELECT * FROM document_requests WHERE id=? AND student_id=?"
        if USE_POSTGRES:
            query += " FOR UPDATE"
        row = connection.execute(query, (request_id, user["identifier"])).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document request not found.")
        if row["status"] != "APPROVED":
            raise HTTPException(status_code=409, detail="A QR code is available only after registrar approval.")
        if row["qr_used_at"]:
            raise HTTPException(status_code=409, detail="This request QR was already used at the counter.")
        if row["qr_download"]:
            return decrypt_json(json.loads(row["qr_download"]), AES_KEY, AAD + b":download")
        issued_at = int(time.time())
        nonce = secrets.token_urlsafe(24)
        backup_code = secrets.token_hex(8).upper()
        backup_code_hash = hashlib.sha256(backup_code.encode("ascii")).hexdigest()
        saved_quantities = json.loads(row["document_quantities_json"] or "{}")
        quantities = {document_id: int(saved_quantities.get(document_id, 1)) for document_id in json.loads(row["document_ids_json"])}
        payload = {
            "requestId": row["id"], "studentId": row["student_id"],
            "documentIds": json.loads(row["document_ids_json"]), "orNumber": row["or_number"],
            "documentQuantities": quantities,
            "undertakingSigned": bool(row["undertaking_signed"]),
            "timestamp": issued_at, "nonce": nonce,
        }
        envelope = encrypt_json(payload, AES_KEY, AAD)
        display_code = "-".join(backup_code[index:index + 4] for index in range(0, len(backup_code), 4))
        download = {"payload": envelope, "backupCode": display_code, "filename": "DOC-SECURE_Request_QR.png"}
        encrypted_download = json.dumps(encrypt_json(download, AES_KEY, AAD + b":download"))
        connection.execute(
            """UPDATE document_requests SET qr_nonce_hash=?, qr_expires_at=NULL, qr_download=?,
               backup_code_hash=?, backup_code_expires_at=NULL, backup_code_used_at=NULL, updated_at=? WHERE id=?""",
            (hashlib.sha256(nonce.encode()).hexdigest(), encrypted_download, backup_code_hash, now_iso(), row["id"]),
        )
        audit(connection, user["identifier"], user["role"], "QR_ISSUED", "document_request", row["id"], {"expiresAt": None})
        return download


@app.get("/api/cashier/payment-queue")
def cashier_queue(user: dict[str, str] = Depends(require_role("cashier"))) -> list[dict[str, Any]]:
    return fetch_requests("r.status='PENDING_PAYMENT_REVIEW'", (), include_proof=True)


@app.get("/api/cashier/students/{student_id}")
def cashier_student_lookup(student_id: str, _user: dict[str, str] = Depends(require_role("cashier"))) -> dict[str, Any]:
    student = get_student(student_id)
    return {key: student[key] for key in ("student_id", "name", "program", "email", "enrollment_status", "balance", "holds")}


@app.post("/api/cashier/requests/{request_id}/verify-payment")
def verify_payment(request_id: str, body: PaymentReview, user: dict[str, str] = Depends(require_role("cashier"))) -> dict[str, Any]:
    if not body.valid and not (body.reason and body.reason.strip()):
        raise HTTPException(status_code=422, detail="Add a reason when rejecting payment proof.")
    next_status = "PENDING_REGISTRAR_REVIEW" if body.valid else "REJECTED"
    reason = None if body.valid else body.reason.strip()
    timestamp = now_iso()
    with database() as connection:
        row = connection.execute("SELECT status FROM document_requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document request not found.")
        if row["status"] != "PENDING_PAYMENT_REVIEW":
            raise HTTPException(status_code=409, detail="This request is no longer waiting for payment review.")
        connection.execute("UPDATE document_requests SET status=?, rejection_stage=?, rejection_reason=?, payment_verified_by=?, payment_verified_at=?, updated_at=? WHERE id=?",
                           (next_status, None if body.valid else "payment", reason, user["identifier"] if body.valid else None, timestamp if body.valid else None, timestamp, request_id))
        audit(connection, user["identifier"], user["role"], "PAYMENT_VERIFIED" if body.valid else "PAYMENT_REJECTED", "document_request", request_id, {"reason": reason})
    return {"request": get_request(request_id)}


@app.get("/api/registrar/requests")
def registrar_queue(user: dict[str, str] = Depends(require_role("registrar"))) -> list[dict[str, Any]]:
    return fetch_requests("r.status='PENDING_REGISTRAR_REVIEW'", (), include_proof=True)


@app.post("/api/registrar/requests/{request_id}/decision")
def registrar_decision(request_id: str, body: RegistrarDecision, user: dict[str, str] = Depends(require_role("registrar"))) -> dict[str, Any]:
    if body.decision == "reject" and not (body.reason and body.reason.strip()):
        raise HTTPException(status_code=422, detail="Provide a clear reason so the student knows what to correct.")
    timestamp = now_iso()
    status = "APPROVED" if body.decision == "approve" else "REJECTED"
    with database() as connection:
        row = connection.execute("SELECT * FROM document_requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document request not found.")
        if row["status"] != "PENDING_REGISTRAR_REVIEW" or not row["payment_verified_at"]:
            raise HTTPException(status_code=409, detail="Cashier must verify the receipt before registrar review.")
        connection.execute("UPDATE document_requests SET status=?, rejection_stage=?, rejection_reason=?, reviewed_by=?, reviewed_at=?, updated_at=? WHERE id=?",
                           (status, None if status == "APPROVED" else "registrar", None if status == "APPROVED" else body.reason.strip(), user["identifier"], timestamp, timestamp, request_id))
        audit(connection, user["identifier"], user["role"], "REQUEST_APPROVED" if status == "APPROVED" else "REQUEST_REJECTED", "document_request", request_id, {"orNumber": row["or_number"], "reason": body.reason if status == "REJECTED" else None})
    return {"request": get_request(request_id)}


@app.post("/api/registrar/verify-qr")
def verify_request_qr(body: EnvelopeRequest, user: dict[str, str] = Depends(require_role("registrar"))) -> dict[str, Any]:
    try:
        payload = decrypt_json(body.envelope, AES_KEY, AAD)
    except (KeyError, ValueError, TypeError, InvalidTag) as exc:
        raise HTTPException(status_code=400, detail="QR authentication failed: the payload is invalid or was changed.") from exc
    timestamp = int(time.time())
    if payload.get("expiresAt") is not None and int(payload["expiresAt"]) < timestamp:
        raise HTTPException(status_code=410, detail="This QR has expired. Ask the student to generate a fresh one.")
    request_id = str(payload.get("requestId", ""))
    nonce_hash = hashlib.sha256(str(payload.get("nonce", "")).encode()).hexdigest()
    with database() as connection:
        row = connection.execute("SELECT * FROM document_requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="The QR does not match a document request.")
        if row["status"] != "APPROVED":
            raise HTTPException(status_code=409, detail="This request is not approved or was already claimed.")
        if row["qr_used_at"]:
            raise HTTPException(status_code=409, detail="This single-use QR was already scanned.")
        expiry = payload.get("expiresAt")
        if row["qr_nonce_hash"] != nonce_hash or (expiry is not None and (row["qr_expires_at"] != expiry or expiry < timestamp)):
            raise HTTPException(status_code=409, detail="This QR was superseded or is no longer valid.")
        saved_quantities = json.loads(row["document_quantities_json"] or "{}")
        quantities = {document_id: int(saved_quantities.get(document_id, 1)) for document_id in json.loads(row["document_ids_json"])}
        if (row["student_id"] != payload.get("studentId") or row["or_number"] != payload.get("orNumber")
                or json.loads(row["document_ids_json"]) != payload.get("documentIds")
                or quantities != payload.get("documentQuantities", {document_id: 1 for document_id in json.loads(row["document_ids_json"])})
                or bool(row["undertaking_signed"]) != bool(payload.get("undertakingSigned"))):
            raise HTTPException(status_code=400, detail="The QR details do not match the approved request.")
        timestamp_text = now_iso()
        updated = connection.execute(
            """UPDATE document_requests SET qr_used_at=?, qr_download=NULL, counter_verified_by=?, counter_verified_at=?, updated_at=?
               WHERE id=? AND status='APPROVED' AND qr_used_at IS NULL AND qr_nonce_hash=?""",
            (timestamp_text, user["identifier"], timestamp_text, timestamp_text, request_id, nonce_hash),
        )
        if updated.rowcount != 1:
            raise HTTPException(status_code=409, detail="This QR is no longer valid.")
        audit(connection, user["identifier"], user["role"], "QR_VERIFIED_AT_COUNTER", "document_request", request_id, {"orNumber": row["or_number"], "nonceHash": nonce_hash})
    request = get_request(request_id)
    return {"verified": True, "request": request, "message": "QR verified. Confirm physical document handover to mark this request claimed."}


@app.post("/api/registrar/verify-backup-code")
def verify_backup_code(body: BackupCodeRequest, user: dict[str, str] = Depends(require_role("registrar"))) -> dict[str, Any]:
    normalized = body.code.replace("-", "").replace(" ", "").strip().upper()
    timestamp = int(time.time())
    error_status: int | None = None
    error_message = "The backup code is invalid, expired, or already used."
    verified_request_id: str | None = None
    with database() as connection:
        connection.execute("DELETE FROM counter_code_attempts WHERE attempted_at < ?", (timestamp - 600,))
        attempts = connection.execute(
            "SELECT COUNT(*) AS count FROM counter_code_attempts WHERE actor_id=? AND attempted_at>=?",
            (user["identifier"], timestamp - 600),
        ).fetchone()["count"]
        if attempts >= 5:
            error_status = 429
            error_message = "Too many backup-code attempts. Try again in 10 minutes."
        else:
            if len(normalized) != 16:
                connection.execute("INSERT INTO counter_code_attempts (actor_id, attempted_at) VALUES (?, ?)", (user["identifier"], timestamp))
                error_status = 400
            else:
                code_hash = hashlib.sha256(normalized.encode("ascii", errors="ignore")).hexdigest()
                row = connection.execute("SELECT * FROM document_requests WHERE backup_code_hash=?", (code_hash,)).fetchone()
                if (not row or row["status"] != "APPROVED" or row["qr_used_at"] or row["backup_code_used_at"]
                        or (row["backup_code_expires_at"] is not None and row["backup_code_expires_at"] < timestamp)):
                    connection.execute("INSERT INTO counter_code_attempts (actor_id, attempted_at) VALUES (?, ?)", (user["identifier"], timestamp))
                    error_status = 400
                else:
                    timestamp_text = now_iso()
                    updated = connection.execute(
                        "UPDATE document_requests SET backup_code_used_at=?, qr_used_at=?, qr_download=NULL, counter_verified_by=?, counter_verified_at=?, updated_at=? WHERE id=? AND status='APPROVED' AND qr_used_at IS NULL AND backup_code_used_at IS NULL AND backup_code_hash=?",
                        (timestamp_text, timestamp_text, user["identifier"], timestamp_text, timestamp_text, row["id"], code_hash),
                    )
                    if updated.rowcount != 1:
                        error_status = 409
                        error_message = "This QR or backup code has already been used."
                    else:
                        verified_request_id = row["id"]
                        audit(connection, user["identifier"], user["role"], "BACKUP_CODE_VERIFIED_AT_COUNTER", "document_request", row["id"], {"codeExpiresAt": row["backup_code_expires_at"]})
    if error_status:
        raise HTTPException(status_code=error_status, detail=error_message)
    request = get_request(verified_request_id)
    return {"verified": True, "request": request, "message": "Backup code verified. Confirm physical document handover to mark this request claimed."}


@app.post("/api/registrar/requests/{request_id}/claim")
def claim_request(request_id: str, user: dict[str, str] = Depends(require_role("registrar"))) -> dict[str, Any]:
    timestamp = now_iso()
    with database() as connection:
        row = connection.execute("SELECT status, counter_verified_at FROM document_requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document request not found.")
        if row["status"] != "APPROVED" or not row["counter_verified_at"]:
            raise HTTPException(status_code=409, detail="Scan and verify the student's current QR before marking a handover.")
        connection.execute("UPDATE document_requests SET status='CLAIMED', claimed_by=?, claimed_at=?, updated_at=? WHERE id=?", (user["identifier"], timestamp, timestamp, request_id))
        audit(connection, user["identifier"], user["role"], "DOCUMENTS_CLAIMED", "document_request", request_id, {"claimedAt": timestamp})
    return {"request": get_request(request_id), "message": "Request marked claimed and written to the audit log."}


@app.get("/api/registrar/audit")
def audit_entries(_user: dict[str, str] = Depends(require_role("registrar"))) -> list[dict[str, Any]]:
    with database() as connection:
        rows = connection.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 100").fetchall()
    return [{"id": row["id"], "actorId": row["actor_id"], "actorRole": row["actor_role"], "action": row["action"], "targetType": row["target_type"], "targetId": row["target_id"], "details": json.loads(row["details_json"]), "createdAt": row["created_at"]} for row in rows]

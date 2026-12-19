import io
import os
import secrets
import sqlite3
import time
import uuid
from datetime import datetime
from math import ceil
from math import ceil
from functools import wraps
from flask import (
    Flask,
    Response,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
import requests
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "hub.db")
DEFAULT_UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")

ALLOWED_EXTENSIONS = {
    "pdf",
    "png",
    "jpg",
    "jpeg",
    "webp",
    "doc",
    "docx",
    "ppt",
    "pptx",
    "txt",
}

DEFAULT_COURSES = [
    ("BCA", "Bachelor of Computer Applications", 6),
    ("BSC", "Bachelor of Science", 6),
    ("BCOM", "Bachelor of Commerce", 6),
]

DEFAULT_SUBJECTS = [
    ("BCA", "Operating Systems", "BCA501", "Sem 5", 0),
    ("BCA", "Computer Networks", "BCA502", "Sem 5", 0),
    ("BCA", "Database Management Systems", "BCA503", "Sem 5", 0),
    ("BCA", "Python Programming", "BCA504", "Sem 5", 1),
    ("BCA", "Data Structures", "BCA505", "Sem 5", 1),
]

DEFAULT_INSTITUTIONAL_USERS = [
    ("Dr. S. Kulkarni", "principal@campus.edu", "Principal@123", "principal"),
    ("Prof. Anand Shetty", "hod@campus.edu", "Hod@12345", "hod"),
    ("Prof. Kavita Rao", "staff@campus.edu", "Staff@123", "staff"),
]

STAFF_ROLES = {"staff", "hod", "principal"}
INSTITUTIONAL_ROLES = {"staff", "hod", "principal", "admin"}
SEMESTER_OPTIONS = ["Sem 1", "Sem 2", "Sem 3", "Sem 4", "Sem 5", "Sem 6"]
FEE_CATEGORIES = ["University Fees", "Exam Fees", "Event Fees"]

OTP_TTL_SECONDS = 300  # 5 minutes
BREVO_SEND_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"

app = Flask(__name__)
IS_PRODUCTION = os.environ.get("APP_ENV", "").strip().lower() == "production" or os.environ.get("RENDER", "").lower() == "true"
_secret_key = os.environ.get("FLASK_SECRET_KEY", "").strip()
if IS_PRODUCTION and not _secret_key:
    raise RuntimeError("Set FLASK_SECRET_KEY in your production environment variables.")
app.config["SECRET_KEY"] = _secret_key or "local-development-only-change-me"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = IS_PRODUCTION
app.config["DATABASE_PATH"] = os.environ.get("DATABASE_PATH", DEFAULT_DB_PATH)
app.config["UPLOAD_FOLDER"] = os.environ.get("UPLOAD_FOLDER", DEFAULT_UPLOAD_FOLDER)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024
app.config["SESSION_PERMANENT"] = False
# Local development uses terminal OTP by default. Production defaults to real email OTP.
_default_otp_mode = "email" if IS_PRODUCTION else "demo"
app.config["OTP_MODE"] = os.environ.get("OTP_MODE", _default_otp_mode).strip().lower()
app.config["GEMINI_API_KEY"] = os.environ.get("GEMINI_API_KEY", "").strip()
app.config["GEMINI_MODEL"] = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
app.config["OLLAMA_URL"] = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
app.config["OLLAMA_MODEL"] = os.environ.get("OLLAMA_MODEL", "qwen2.5:3b")
app.config["OLLAMA_API_KEY"] = os.environ.get("OLLAMA_API_KEY", "").strip()


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        db_path = app.config["DATABASE_PATH"]
        db_dir = os.path.dirname(db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(error=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _clean_code_part(raw: str, fallback: str, max_len: int = 6) -> str:
    cleaned = "".join(ch for ch in (raw or "").upper() if ch.isalnum())
    return (cleaned[:max_len]) if cleaned else fallback


def generate_register_no(db: sqlite3.Connection, user_id: int) -> str:
    """Format: <UNIVERSITY><YY><COLLEGE><UNIQUE_NO>, e.g., UUCMS26GFGCB0001."""
    uni_code = _clean_code_part(os.environ.get("UNIVERSITY_CODE", "UUCMS"), "UUCMS", 8)
    year_yy = time.strftime("%y", time.localtime(int(time.time())))
    clg_code = _clean_code_part(os.environ.get("COLLEGE_SHORT_CODE", "GFGCB"), "GFGCB", 6)

    for _ in range(20):
        candidate = f"{uni_code}{year_yy}{clg_code}{int(user_id):04d}"
        exists = db.execute(
            "SELECT id FROM users WHERE register_no = ? AND id != ?",
            (candidate, user_id),
        ).fetchone()
        if not exists:
            return candidate
        user_id += 1

    return f"{uni_code}{year_yy}{clg_code}{secrets.token_hex(2).upper()}"


def ensure_student_register_no(db: sqlite3.Connection, user_row) -> str:
    reg_no = (user_row["register_no"] or "").strip().upper()
    if reg_no:
        return reg_no
    new_reg = generate_register_no(db, int(user_row["id"]))
    db.execute(
        "UPDATE users SET register_no = ? WHERE id = ?",
        (new_reg, user_row["id"]),
    )
    db.commit()
    return new_reg


def init_db() -> None:
    db_path = app.config["DATABASE_PATH"]
    upload_folder = app.config["UPLOAD_FOLDER"]
    db_dir = os.path.dirname(db_path)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    os.makedirs(upload_folder, exist_ok=True)

    schema_path = os.path.join(BASE_DIR, "schema.sql")
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())

        user_cols = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
        if "register_no" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN register_no TEXT")
        if "is_suspended" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN is_suspended INTEGER NOT NULL DEFAULT 0")
        if "suspended_until" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN suspended_until INTEGER")
        if "must_change_creds" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN must_change_creds INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_register_no ON users(register_no) WHERE register_no IS NOT NULL;"
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS campus_album (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                caption TEXT,
                category TEXT NOT NULL DEFAULT 'Campus Life',
                image_path TEXT NOT NULL,
                uploaded_by_name TEXT,
                uploaded_by_role TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
            );
            """
        )

        subj_cols = [r[1] for r in conn.execute("PRAGMA table_info(subjects)").fetchall()]
        if "is_optional" not in subj_cols:
            conn.execute("ALTER TABLE subjects ADD COLUMN is_optional INTEGER NOT NULL DEFAULT 0")

        for tbl in ("internal_marks", "attendance_records", "semester_results"):
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
            if "register_no" not in cols:
                conn.execute(f"ALTER TABLE {tbl} ADD COLUMN register_no TEXT")

        pay_cols = [r[1] for r in conn.execute("PRAGMA table_info(fee_payments)").fetchall()]
        if "receipt_no" not in pay_cols:
            conn.execute("ALTER TABLE fee_payments ADD COLUMN receipt_no TEXT")

        fee_cols = [r[1] for r in conn.execute("PRAGMA table_info(fee_items)").fetchall()]
        if "admin_email" not in fee_cols:
            conn.execute("ALTER TABLE fee_items ADD COLUMN admin_email TEXT")

        course_count = conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
        if course_count == 0:
            conn.executemany(
                "INSERT INTO courses (code, name, total_semesters) VALUES (?, ?, ?)",
                DEFAULT_COURSES,
            )

        subj_count = conn.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]
        if subj_count == 0:
            for course_code, subj_name, subj_code, sem, is_opt in DEFAULT_SUBJECTS:
                row = conn.execute(
                    "SELECT id FROM courses WHERE code = ?", (course_code,)
                ).fetchone()
                if row:
                    conn.execute(
                        """
                        INSERT INTO subjects (course_id, name, code, semester, is_optional)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (row[0], subj_name, subj_code, sem, is_opt),
                    )

        staff_count = conn.execute(
            "SELECT COUNT(*) FROM users WHERE role IN ('staff', 'hod', 'principal')"
        ).fetchone()[0]
        if staff_count == 0:
            for name, email, raw_pw, role in DEFAULT_INSTITUTIONAL_USERS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO users (name, email, password_hash, role, is_verified)
                    VALUES (?, ?, ?, ?, 1)
                    """,
                    (name, email.lower(), generate_password_hash(raw_pw), role),
                )

        existing_students = conn.execute(
            "SELECT id, register_no FROM users WHERE role = 'student' ORDER BY id ASC"
        ).fetchall()
        for stu in existing_students:
            ensure_student_register_no(conn, stu)

        conn.commit()


def current_role() -> str | None:
    if session.get("is_admin") or session.get("user_role") == "admin":
        return "admin"
    return session.get("user_role")


def is_authenticated() -> bool:
    return current_role() is not None


def is_admin_logged_in() -> bool:
    return current_role() == "admin"


def is_institutional_user() -> bool:
    return current_role() in INSTITUTIONAL_ROLES


def login_required(view_func):
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if not is_authenticated():
            flash("Please sign in to access your portal.", "error")
            return redirect(url_for("student_login", next=request.path))
        return view_func(*args, **kwargs)

    return wrapped_view


def admin_required(view_func):
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if not is_admin_logged_in():
            flash("Please log in as an administrator to perform this action.", "error")
            return redirect(url_for("admin_login", next=request.path))
        return view_func(*args, **kwargs)

    return wrapped_view


def institutional_required(view_func):
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if not is_institutional_user():
            flash(
                "Please log in as Staff, HOD, Principal, or Admin to perform this action.",
                "error",
            )
            return redirect(url_for("institutional_login", next=request.path))
        return view_func(*args, **kwargs)

    return wrapped_view


def allowed_file(filename: str) -> bool:
    if "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in ALLOWED_EXTENSIONS


def generate_otp(ttl_seconds: int = OTP_TTL_SECONDS) -> tuple[str, int]:
    code = f"{secrets.randbelow(1_000_000):06d}"
    expires_at = int(time.time()) + ttl_seconds
    return code, expires_at


def send_otp_email(to_email: str, name: str, otp_code: str) -> None:
    # Demo mode is for local development only; production defaults to email.
    otp_mode = app.config["OTP_MODE"]
    if otp_mode == "demo":
        print("\n" + "=" * 48)
        print("             CAMPUSCONNECT PRO")
        print("                DEMO OTP")
        print("=" * 48)
        print(f"Email : {to_email}")
        print(f"OTP   : {otp_code}")
        print("Valid for 5 minutes")
        print("=" * 48 + "\n", flush=True)
        return
    if otp_mode != "email":
        raise RuntimeError("Invalid OTP_MODE. Use 'demo' or 'email'.")

    api_key = os.environ.get("BREVO_API_KEY", "").strip()
    sender_email = (
        os.environ.get("MAIL_SENDER_EMAIL")
        or os.environ.get("MAIL_USERNAME")
        or ""
    ).strip()
    sender_name = os.environ.get("MAIL_SENDER_NAME", "CampusConnect").strip()

    if not api_key:
        raise RuntimeError("BREVO_API_KEY must be configured in environment variables.")
    if not sender_email:
        raise RuntimeError(
            "MAIL_SENDER_EMAIL or MAIL_USERNAME must be configured in environment variables."
        )

    headers = {
        "accept": "application/json",
        "api-key": api_key,
        "content-type": "application/json",
    }
    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": to_email, "name": name}],
        "subject": "Your Verification Code — CampusConnect",
        "textContent": (
            f"Hi {name},\n\n"
            f"Your 6-digit verification code is: {otp_code}\n"
            f"This code expires in 5 minutes.\n"
        ),
        "htmlContent": (
            f"<p>Hi {name},</p>"
            f"<p>Your 6-digit verification code is: <strong>{otp_code}</strong></p>"
            f"<p>This code expires in 5 minutes.</p>"
        ),
    }

    try:
        response = requests.post(
            BREVO_SEND_EMAIL_URL,
            json=payload,
            headers=headers,
            timeout=15,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"Failed to reach Brevo email API: {exc}") from exc

    if response.status_code not in (200, 201, 202):
        raise RuntimeError(f"Brevo API error ({response.status_code}): {response.text}")


def _pdf_escape(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )


def build_official_receipt_pdf(
    receipt_no: str,
    recipient_name: str,
    register_no: str,
    course_sem: str,
    event_reason: str,
    fee_category: str,
    amount_inr: float,
    date_time_str: str,
) -> bytes:
    """Generate a clean, bordered official college payment slip PDF."""
    ops = [
        "0.12 0.11 0.29 RG",
        "2 w",
        "45 340 505 455 re S",
        "0.78 0.82 0.88 RG",
        "0.8 w",
        "52 347 491 441 re S",
        "0.12 0.11 0.29 rg",
        "52 718 491 70 re f",
        "BT",
        "1 1 1 rg",
        "/F2 15 Tf",
        "138 758 Td",
        "(GOVT FIRST GRADE COLLEGE, BADAMI) Tj",
        "/F1 10 Tf",
        "68 -18 Td",
        "(OFFICIAL FEE PAYMENT RECEIPT) Tj",
        "ET",
        "0.94 0.96 0.99 rg",
        "52 686 491 32 re f",
        "BT",
        "0.06 0.09 0.16 rg",
        "/F2 10 Tf",
        "68 698 Td",
        f"(Receipt No : {_pdf_escape(receipt_no)}) Tj",
        "325 0 Td",
        "0.05 0.45 0.25 rg",
        "(STATUS : PAID) Tj",
        "ET",
    ]

    rows = [
        ("Name", recipient_name),
        ("Register No", register_no),
        ("Course / Sem", course_sem),
        ("Event / Reason", event_reason),
        ("Fee Category", fee_category),
        ("Amount Paid", f"INR {amount_inr:.2f}"),
        ("Collected By", "Admin"),
        ("Date and Time", date_time_str),
    ]

    y = 652
    for idx, (label, val) in enumerate(rows):
        if idx % 2 == 1:
            ops.extend([
                "0.97 0.98 0.99 rg",
                f"56 {y - 8} 483 28 re f",
            ])
        ops.extend([
            "0.88 0.91 0.94 RG",
            "0.5 w",
            f"56 {y - 8} m 539 {y - 8} l S",
            "BT",
            "0.28 0.33 0.41 rg",
            "/F2 10.5 Tf",
            f"70 {y} Td",
            f"({_pdf_escape(label)}) Tj",
            "0.06 0.09 0.16 rg",
            "/F1 10.5 Tf",
            "145 0 Td",
            f"(:  {_pdf_escape(val)}) Tj",
            "ET",
        ])
        y -= 32

    ops.extend([
        "0.12 0.11 0.29 RG",
        "0.8 w",
        "390 385 m 520 385 l S",
        "BT",
        "0.28 0.33 0.41 rg",
        "/F2 9.5 Tf",
        "405 370 Td",
        "(Authorized Signatory) Tj",
        "/F1 8.5 Tf",
        "-335 0 Td",
        "(System-generated receipt - Govt First Grade College, Badami) Tj",
        "ET",
    ])

    stream_data = "\n".join(ops).encode("latin-1", errors="replace")

    obj1 = b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    obj2 = b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    obj3 = (
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>\nendobj\n"
    )
    obj4 = b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
    obj5 = b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n"
    obj6 = (
        f"6 0 obj\n<< /Length {len(stream_data)} >>\nstream\n".encode("ascii")
        + stream_data
        + b"\nendstream\nendobj\n"
    )

    body = obj1 + obj2 + obj3 + obj4 + obj5 + obj6
    header = b"%PDF-1.4\n"
    offsets = []
    pos = len(header)
    for obj in (obj1, obj2, obj3, obj4, obj5, obj6):
        offsets.append(pos)
        pos += len(obj)

    xref_pos = pos
    xref = [f"xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n".encode("ascii")]
    for off in offsets:
        xref.append(f"{off:010d} 00000 n \n".encode("ascii"))

    trailer = (
        f"trailer\n<< /Size {len(offsets) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return header + body + b"".join(xref) + trailer


def resolve_student_record(
    db: sqlite3.Connection,
    register_no: str = "",
    student_name: str = "",
    student_email: str = "",
):
    reg_clean = (register_no or "").strip().upper()
    name_clean = (student_name or "").strip()
    email_clean = (student_email or "").strip().lower()

    row = None
    if reg_clean:
        row = db.execute(
            """
            SELECT u.id, u.register_no, u.name, u.email, u.course_id, u.semester,
                   c.code AS course_code, c.name AS course_name
            FROM users u
            LEFT JOIN courses c ON u.course_id = c.id
            WHERE u.role = 'student' AND UPPER(u.register_no) = ?
            """,
            (reg_clean,),
        ).fetchone()
    elif name_clean:
        row = db.execute(
            """
            SELECT u.id, u.register_no, u.name, u.email, u.course_id, u.semester,
                   c.code AS course_code, c.name AS course_name
            FROM users u
            LEFT JOIN courses c ON u.course_id = c.id
            WHERE u.role = 'student' AND LOWER(u.name) = LOWER(?)
            ORDER BY u.id DESC
            LIMIT 1
            """,
            (name_clean,),
        ).fetchone()
    elif email_clean:
        row = db.execute(
            """
            SELECT u.id, u.register_no, u.name, u.email, u.course_id, u.semester,
                   c.code AS course_code, c.name AS course_name
            FROM users u
            LEFT JOIN courses c ON u.course_id = c.id
            WHERE u.role = 'student' AND LOWER(u.email) = ?
            """,
            (email_clean,),
        ).fetchone()

    if row:
        reg_val = ensure_student_register_no(db, row)
        return {
            "id": row["id"],
            "register_no": reg_val,
            "name": row["name"],
            "email": row["email"],
            "course_id": row["course_id"],
            "course_code": row["course_code"],
            "course_name": row["course_name"],
            "semester": row["semester"],
        }
    return None


def _resolve_admin_credentials(db: sqlite3.Connection, username_input: str, password_input: str):
    """Check DB-stored admin accounts first, then fallback to environment root admin."""
    clean_user = (username_input or "").strip()
    clean_pass = password_input or ""
    if not clean_user or not clean_pass:
        return None, "Invalid administrator username or password."

    db_admin = db.execute(
        """
        SELECT id, name, email, password_hash, role, is_verified, must_change_creds
        FROM users
        WHERE role = 'admin' AND (LOWER(name) = LOWER(?) OR LOWER(email) = LOWER(?))
        ORDER BY id DESC
        LIMIT 1
        """,
        (clean_user, clean_user),
    ).fetchone()

    if db_admin:
        if db_admin["is_verified"] != 1:
            return None, "This admin account is not verified."
        if not check_password_hash(db_admin["password_hash"], clean_pass):
            return None, "Invalid administrator username or password."
        return {
            "user_id": db_admin["id"],
            "username": db_admin["name"],
            "email": db_admin["email"],
            "must_change_creds": bool(db_admin["must_change_creds"]),
            "is_env_root": False,
        }, None

    expected_user = (
        os.environ.get("ADMIN_USERNAME")
        or os.environ.get("ROOT_ADMIN_EMAIL")
        or "admin"
    ).strip()
    expected_pass = (
        os.environ.get("ADMIN_PASSWORD")
        or os.environ.get("ROOT_ADMIN_PASSWORD")
        or "admin123"
    ).strip()
    root_email = (
        os.environ.get("ROOT_ADMIN_EMAIL")
        or os.environ.get("MAIL_USERNAME")
        or "manjunatha65564@gmail.com"
    ).strip().lower()

    if clean_user == expected_user and clean_pass == expected_pass:
        return {
            "user_id": None,
            "username": expected_user,
            "email": root_email,
            "must_change_creds": False,
            "is_env_root": True,
        }, None

    return None, "Invalid administrator username or password."


@app.errorhandler(RequestEntityTooLarge)
def handle_large_file(error):
    flash("File is too large. Maximum allowed size is 25 MB.", "error")
    return redirect(request.referrer or url_for("index"))


@app.context_processor
def inject_globals():
    return {
        "is_authenticated": is_authenticated(),
        "is_admin": is_admin_logged_in(),
        "is_institutional": is_institutional_user(),
        "current_role": current_role(),
        "current_user_name": session.get("user_name"),
        "current_user_email": session.get("user_email"),
        "current_register_no": session.get("register_no"),
        "current_course_code": session.get("course_code"),
        "current_semester": session.get("semester"),
        "semester_options": SEMESTER_OPTIONS,
        "fee_categories": FEE_CATEGORIES,
    }


@app.route("/api/institutional-accounts")
def api_institutional_accounts():
    role = (request.args.get("role") or "").strip().lower()
    db = get_db()
    if role in STAFF_ROLES:
        rows = db.execute(
            """
            SELECT id, name, email, role
            FROM users
            WHERE role = ? AND is_verified = 1
            ORDER BY name ASC
            """,
            (role,),
        ).fetchall()
    else:
        rows = db.execute(
            """
            SELECT id, name, email, role
            FROM users
            WHERE role IN ('staff', 'hod', 'principal') AND is_verified = 1
            ORDER BY role ASC, name ASC
            """,
        ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/student-lookup")
@admin_required
def api_student_lookup():
    db = get_db()
    reg_no = (request.args.get("register_no") or "").strip().upper()
    name = (request.args.get("name") or "").strip()

    student = resolve_student_record(db, register_no=reg_no, student_name=name)
    if not student:
        return jsonify({"found": False, "subjects": []})

    subjects = []
    if student["course_id"] and student["semester"]:
        subj_rows = db.execute(
            """
            SELECT id, name, code, semester, is_optional
            FROM subjects
            WHERE course_id = ? AND semester = ?
            ORDER BY is_optional ASC, name ASC
            """,
            (student["course_id"], student["semester"]),
        ).fetchall()
        subjects = [
            {
                "id": s["id"],
                "name": s["name"],
                "code": s["code"] or "",
                "semester": s["semester"],
                "category": "Optional" if s["is_optional"] else "Core",
            }
            for s in subj_rows
        ]

    return jsonify({"found": True, "student": student, "subjects": subjects})


@app.route("/login", methods=["GET", "POST"])
def student_login():
    if is_authenticated():
        return redirect(url_for("index"))

    db = get_db()
    next_url = request.args.get("next") or request.form.get("next") or url_for("index")

    institutional_accounts = db.execute(
        """
        SELECT id, name, email, role
        FROM users
        WHERE role = 'hod' AND is_verified = 1
        ORDER BY name ASC
        """
    ).fetchall()

    if request.method == "POST":
        register_no_input = (
            request.form.get("register_no") or request.form.get("email") or ""
        ).strip().upper()
        password = request.form.get("password") or ""

        if not register_no_input or not password:
            flash("Register Number and Password are required.", "error")
            return render_template(
                "login.html",
                next_url=next_url,
                institutional_accounts=institutional_accounts,
            )

        user = db.execute(
            """
            SELECT u.id, u.register_no, u.name, u.email, u.password_hash, u.role,
                   u.course_id, u.semester, u.is_verified, u.is_suspended, u.suspended_until,
                   c.code AS course_code
            FROM users u
            LEFT JOIN courses c ON u.course_id = c.id
            WHERE u.role = 'student' AND UPPER(u.register_no) = ?
            """,
            (register_no_input,),
        ).fetchone()

        if user and user["is_suspended"] == 1:
            now = int(time.time())
            until = user["suspended_until"]
            if until and now >= int(until):
                db.execute(
                    "UPDATE users SET is_suspended = 0, suspended_until = NULL WHERE id = ?",
                    (user["id"],),
                )
                db.commit()
            else:
                if until:
                    until_str = time.strftime("%d %b %Y, %I:%M %p", time.localtime(int(until)))
                    flash(f"Your account is suspended until {until_str}.", "error")
                else:
                    flash("Your account has been permanently suspended by Admin.", "error")
                return render_template(
                    "login.html",
                    next_url=next_url,
                    institutional_accounts=institutional_accounts,
                )

        if (
            user
            and user["is_verified"] == 1
            and check_password_hash(user["password_hash"], password)
        ):
            reg_no = ensure_student_register_no(db, user)
            session.clear()
            session.permanent = False
            session["user_id"] = user["id"]
            session["register_no"] = reg_no
            session["user_name"] = user["name"]
            session["user_email"] = user["email"]
            session["user_role"] = "student"
            session["course_id"] = user["course_id"]
            session["course_code"] = user["course_code"]
            session["semester"] = user["semester"]
            flash(
                f"Welcome back, {user['name']}! Register No: {reg_no} ({user['course_code'] or ''} {user['semester'] or ''}).",
                "success",
            )
            return redirect(next_url)

        flash("Invalid Register Number or password, or account not yet verified.", "error")

    return render_template(
        "login.html",
        next_url=next_url,
        institutional_accounts=institutional_accounts,
    )


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    db = get_db()
    step = (request.form.get("step") or request.args.get("step") or "request").strip()

    if request.method == "POST":
        if step == "request":
            identifier = (request.form.get("identifier") or "").strip()
            if not identifier:
                flash("Enter your Register Number or registered Email.", "error")
                return render_template("forgot_password.html", step="request")

            student = db.execute(
                """
                SELECT id, register_no, name, email, is_verified
                FROM users
                WHERE role = 'student'
                  AND (UPPER(register_no) = UPPER(?) OR LOWER(email) = LOWER(?))
                ORDER BY id DESC
                LIMIT 1
                """,
                (identifier, identifier),
            ).fetchone()

            if not student:
                flash("No student account found with that Register Number or Email.", "error")
                return render_template("forgot_password.html", step="request")

            if student["is_verified"] != 1:
                flash("Your account is not verified yet. Complete signup verification first.", "error")
                return redirect(url_for("signup"))

            reg_no = ensure_student_register_no(db, student)
            otp_code, expires_at = generate_otp()
            try:
                db.execute(
                    "UPDATE users SET otp_code = ?, otp_expires_at = ? WHERE id = ?",
                    (otp_code, expires_at, student["id"]),
                )
                db.commit()
                send_otp_email(student["email"], student["name"], otp_code)
            except Exception as exc:
                flash(f"Could not send reset OTP: {exc}", "error")
                return render_template("forgot_password.html", step="request")

            session["reset_student_id"] = student["id"]
            session["reset_student_email"] = student["email"]
            session["reset_student_reg"] = reg_no
            if app.config["OTP_MODE"] == "demo":
                flash("Demo password-reset OTP printed in the VS Code terminal. It expires in 5 minutes.", "success")
            else:
                flash(f"A 6-digit password reset OTP was sent to {student['email']}.", "success")
            return render_template(
                "forgot_password.html",
                step="reset",
                email=student["email"],
                register_no=reg_no,
            )

        elif step == "reset":
            student_id = session.get("reset_student_id")
            student_email = session.get("reset_student_email")
            student_reg = session.get("reset_student_reg")
            if not student_id or not student_email:
                flash("Please request a password reset OTP first.", "error")
                return redirect(url_for("forgot_password"))

            entered_otp = (request.form.get("otp") or "").strip()
            new_password = request.form.get("new_password") or ""
            confirm_password = request.form.get("confirm_password") or ""

            if len(new_password) < 6:
                flash("New password must be at least 6 characters.", "error")
                return render_template(
                    "forgot_password.html",
                    step="reset",
                    email=student_email,
                    register_no=student_reg,
                )

            if new_password != confirm_password:
                flash("New password and confirm password do not match.", "error")
                return render_template(
                    "forgot_password.html",
                    step="reset",
                    email=student_email,
                    register_no=student_reg,
                )

            student = db.execute(
                "SELECT id, otp_code, otp_expires_at FROM users WHERE id = ? AND role = 'student'",
                (int(student_id),),
            ).fetchone()

            if not student or not student["otp_code"] or not student["otp_expires_at"]:
                flash("No active reset OTP found. Please request a new code.", "error")
                return redirect(url_for("forgot_password"))

            if int(time.time()) > int(student["otp_expires_at"]):
                flash("Reset OTP expired. Please request a new code.", "error")
                return redirect(url_for("forgot_password"))

            if not secrets.compare_digest(entered_otp, str(student["otp_code"])):
                flash("Invalid 6-digit OTP.", "error")
                return render_template(
                    "forgot_password.html",
                    step="reset",
                    email=student_email,
                    register_no=student_reg,
                )

            db.execute(
                """
                UPDATE users
                SET password_hash = ?, otp_code = NULL, otp_expires_at = NULL
                WHERE id = ? AND role = 'student'
                """,
                (generate_password_hash(new_password), int(student_id)),
            )
            db.commit()

            session.pop("reset_student_id", None)
            session.pop("reset_student_email", None)
            session.pop("reset_student_reg", None)
            flash(
                f"Password reset successful! Sign in with Register No {student_reg}.",
                "success",
            )
            return redirect(url_for("student_login"))

    return render_template("forgot_password.html", step="request")


@app.route("/signup", methods=["GET", "POST"])
@app.route("/register", methods=["GET", "POST"])
def signup():
    db = get_db()
    courses = db.execute("SELECT * FROM courses ORDER BY code ASC").fetchall()

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        course_id_raw = (request.form.get("course_id") or "").strip()
        semester = (request.form.get("semester") or "").strip()

        if (
            not name
            or not email
            or len(password) < 6
            or not course_id_raw.isdigit()
            or semester not in SEMESTER_OPTIONS
        ):
            flash(
                "Please enter your full name, valid email, password (6+ chars), course, and semester.",
                "error",
            )
            return render_template(
                "register.html",
                courses=courses,
                name=name,
                email=email,
                selected_course_id=course_id_raw,
                selected_semester=semester,
            )

        course_id = int(course_id_raw)
        otp_code, expires_at = generate_otp()
        pw_hash = generate_password_hash(password)

        existing = db.execute(
            "SELECT id, register_no, is_verified FROM users WHERE email = ?", (email,)
        ).fetchone()

        if existing and existing["is_verified"] == 1:
            flash("An account with this email is already verified. Please sign in.", "error")
            return redirect(url_for("student_login"))

        try:
            if existing:
                reg_no = ensure_student_register_no(db, existing)
                db.execute(
                    """
                    UPDATE users
                    SET register_no = ?, name = ?, password_hash = ?, course_id = ?, semester = ?,
                        otp_code = ?, otp_expires_at = ?
                    WHERE id = ?
                    """,
                    (reg_no, name, pw_hash, course_id, semester, otp_code, expires_at, existing["id"]),
                )
            else:
                cur = db.execute(
                    """
                    INSERT INTO users (name, email, password_hash, role, course_id, semester, is_verified, otp_code, otp_expires_at)
                    VALUES (?, ?, ?, 'student', ?, ?, 0, ?, ?)
                    """,
                    (name, email, pw_hash, course_id, semester, otp_code, expires_at),
                )
                reg_no = generate_register_no(db, cur.lastrowid)
                db.execute(
                    "UPDATE users SET register_no = ? WHERE id = ?",
                    (reg_no, cur.lastrowid),
                )
            db.commit()
            send_otp_email(email, name, otp_code)
        except Exception as exc:
            flash(f"Could not send verification email: {exc}", "error")
            return render_template("register.html", courses=courses, name=name, email=email)

        session["pending_email"] = email
        if app.config["OTP_MODE"] == "demo":
            flash("Demo verification OTP printed in the VS Code terminal. It expires in 5 minutes.", "success")
        else:
            flash("We sent a 6-digit verification code to your email.", "success")
        return redirect(url_for("verify_otp"))

    return render_template("register.html", courses=courses)


@app.route("/verify-otp", methods=["GET", "POST"])
def verify_otp():
    email = session.get("pending_email")
    if not email:
        flash("Please complete registration first.", "error")
        return redirect(url_for("signup"))

    if request.method == "POST":
        entered_otp = (request.form.get("otp") or "").strip()
        db = get_db()
        user = db.execute(
            """
            SELECT u.id, u.register_no, u.name, u.email, u.role, u.course_id, u.semester,
                   u.otp_code, u.otp_expires_at, c.code AS course_code
            FROM users u
            LEFT JOIN courses c ON u.course_id = c.id
            WHERE u.email = ?
            """,
            (email,),
        ).fetchone()

        now = int(time.time())
        if not user or not user["otp_code"] or not user["otp_expires_at"]:
            flash("No active verification code found. Request a new code.", "error")
            return render_template("verify_otp.html", email=email)

        if now > int(user["otp_expires_at"]):
            flash("Verification code has expired. Click Resend Code.", "error")
            return render_template("verify_otp.html", email=email)

        if not secrets.compare_digest(entered_otp, str(user["otp_code"])):
            flash("Invalid verification code. Please check and try again.", "error")
            return render_template("verify_otp.html", email=email)

        reg_no = ensure_student_register_no(db, user) if user["role"] == "student" else None
        db.execute(
            "UPDATE users SET is_verified = 1, otp_code = NULL, otp_expires_at = NULL WHERE id = ?",
            (user["id"],),
        )
        db.commit()

        session.clear()
        session.permanent = False
        session["user_id"] = user["id"]
        session["register_no"] = reg_no
        session["user_name"] = user["name"]
        session["user_email"] = user["email"]
        session["user_role"] = user["role"]
        session["course_id"] = user["course_id"]
        session["course_code"] = user["course_code"]
        session["semester"] = user["semester"]
        msg = f"Email verified! Register No: {reg_no}" if reg_no else "Email verified! Welcome to CampusConnect."
        flash(msg, "success")
        return redirect(url_for("index"))

    return render_template("verify_otp.html", email=email)


@app.route("/resend-otp", methods=["POST"])
def resend_otp():
    email = session.get("pending_email")
    if not email:
        return redirect(url_for("signup"))

    db = get_db()
    user = db.execute(
        "SELECT id, name FROM users WHERE email = ?", (email,)
    ).fetchone()
    if not user:
        return redirect(url_for("signup"))

    otp_code, expires_at = generate_otp()
    try:
        db.execute(
            "UPDATE users SET otp_code = ?, otp_expires_at = ? WHERE id = ?",
            (otp_code, expires_at, user["id"]),
        )
        db.commit()
        send_otp_email(email, user["name"], otp_code)
        if app.config["OTP_MODE"] == "demo":
            flash("New demo OTP printed in the VS Code terminal.", "success")
        else:
            flash("A new 6-digit verification code has been sent.", "success")
    except Exception as exc:
        flash(f"Failed to resend verification code: {exc}", "error")

    return redirect(url_for("verify_otp"))


@app.route("/institutional/login", methods=["GET", "POST"])
@app.route("/staff/login", methods=["GET", "POST"])
def institutional_login():
    db = get_db()
    next_url = request.args.get("next") or request.form.get("next") or url_for("index")

    selected_role = (request.args.get("role") or request.form.get("role") or "HOD").strip()
    role_key = selected_role.lower()
    if role_key not in STAFF_ROLES:
        role_key = "hod"
        selected_role = "HOD"

    accounts = db.execute(
        """
        SELECT id, name, email, role
        FROM users
        WHERE role = ? AND is_verified = 1
        ORDER BY name ASC
        """,
        (role_key,),
    ).fetchall()

    selected_email = (
        request.form.get("account_email") or request.form.get("email") or ""
    ).strip().lower()
    action = (request.form.get("action") or "login").strip()

    if request.method == "POST":
        if action in ("send_otp", "reset_otp"):
            if not selected_email:
                flash("Please select a registered institutional email.", "error")
            else:
                user = db.execute(
                    "SELECT id, name, email, role FROM users WHERE email = ? AND role IN ('staff', 'hod', 'principal')",
                    (selected_email,),
                ).fetchone()
                if not user:
                    flash("No institutional account found with that email.", "error")
                else:
                    otp_code, expires_at = generate_otp()
                    try:
                        db.execute(
                            "UPDATE users SET otp_code = ?, otp_expires_at = ? WHERE id = ?",
                            (otp_code, expires_at, user["id"]),
                        )
                        db.commit()
                        send_otp_email(user["email"], user["name"], otp_code)
                        session["pending_email"] = user["email"]
                        if app.config["OTP_MODE"] == "demo":
                            flash("Demo verification OTP printed in the VS Code terminal.", "success")
                        else:
                            flash("Verification OTP sent to your registered email.", "success")
                        return redirect(url_for("verify_otp"))
                    except Exception as exc:
                        flash(f"Could not send OTP: {exc}", "error")
        else:
            password = request.form.get("password") or ""
            user = db.execute(
                """
                SELECT id, name, email, password_hash, role, is_verified
                FROM users
                WHERE email = ?
                """,
                (selected_email,),
            ).fetchone()

            if (
                user
                and user["role"] == role_key
                and user["is_verified"] == 1
                and check_password_hash(user["password_hash"], password)
            ):
                session.clear()
                session.permanent = False
                session["user_id"] = user["id"]
                session["user_name"] = user["name"]
                session["user_email"] = user["email"]
                session["user_role"] = user["role"]
                flash(f"Signed in as {user['role'].upper()} — {user['name']}.", "success")
                return redirect(next_url)

            flash("Invalid institutional account, role, or password.", "error")

    return render_template(
        "institutional_login.html",
        next_url=next_url,
        selected_role=selected_role,
        accounts=accounts,
        selected_email=selected_email,
    )


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    db = get_db()
    next_url = request.args.get("next") or request.form.get("next") or url_for("index")

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        change_now = request.form.get("change_on_login") == "1"

        matched, err = _resolve_admin_credentials(db, username, password)
        if not matched:
            flash(err or "Invalid administrator username or password.", "error")
            return render_template(
                "admin_login.html",
                next_url=next_url,
                username_val=username,
                password_val=password,
                must_change_now=change_now,
                prompt_new_creds=False,
            )

        must_change = bool(matched["must_change_creds"] or change_now)
        if must_change and request.form.get("confirm_credential_change") != "1":
            flash(
                "Set your new Admin Username and Password below to continue login.",
                "success",
            )
            return render_template(
                "admin_login.html",
                next_url=next_url,
                username_val=username,
                password_val=password,
                must_change_now=True,
                prompt_new_creds=True,
                suggested_username=matched["username"],
            )

        final_username = matched["username"]
        final_password_hash = None

        if must_change:
            new_username = (request.form.get("new_username") or "").strip()
            new_password = request.form.get("new_password") or ""
            if not new_username or len(new_password) < 6:
                flash(
                    "New username is required and new password must be at least 6 characters.",
                    "error",
                )
                return render_template(
                    "admin_login.html",
                    next_url=next_url,
                    username_val=username,
                    password_val=password,
                    must_change_now=True,
                    prompt_new_creds=True,
                    suggested_username=new_username or matched["username"],
                )
            final_username = new_username
            final_password_hash = generate_password_hash(new_password)

        otp_code, expires_at = generate_otp()
        try:
            send_otp_email(matched["email"], final_username, otp_code)
        except Exception as exc:
            flash(f"Could not send Admin 2-Step OTP: {exc}", "error")
            return render_template(
                "admin_login.html",
                next_url=next_url,
                username_val=username,
                password_val=password,
                must_change_now=must_change,
                prompt_new_creds=must_change,
                suggested_username=final_username,
            )

        session.clear()
        session.permanent = False
        session["pending_admin_user_id"] = matched["user_id"]
        session["pending_admin_user"] = final_username
        session["pending_admin_new_pw_hash"] = final_password_hash
        session["pending_admin_clear_flag"] = bool(must_change)
        session["pending_admin_email"] = matched["email"]
        session["pending_admin_otp"] = otp_code
        session["pending_admin_expires"] = expires_at
        session["pending_admin_next"] = next_url
        if app.config["OTP_MODE"] == "demo":
            flash("Step 1 verified. Admin demo OTP printed in the VS Code terminal.", "success")
        else:
            flash(f"Step 1 verified. A 6-digit OTP was sent to {matched['email']}.", "success")
        return redirect(url_for("admin_verify_otp"))

    return render_template(
        "admin_login.html",
        next_url=next_url,
        must_change_now=False,
        prompt_new_creds=False,
    )


@app.route("/admin/verify-otp", methods=["GET", "POST"])
def admin_verify_otp():
    admin_email = session.get("pending_admin_email")
    expected_otp = session.get("pending_admin_otp")
    expires_at = session.get("pending_admin_expires")

    if not admin_email or not expected_otp or not expires_at:
        flash("Please complete Step 1 of Admin login first.", "error")
        return redirect(url_for("admin_login"))

    if request.method == "POST":
        entered_otp = (request.form.get("otp") or "").strip()
        if int(time.time()) > int(expires_at):
            session.clear()
            flash("Admin OTP expired. Please log in again.", "error")
            return redirect(url_for("admin_login"))

        if not secrets.compare_digest(entered_otp, str(expected_otp)):
            flash("Invalid 6-digit Admin OTP.", "error")
            return render_template("admin_verify_otp.html", email=admin_email)

        db = get_db()
        admin_user_id = session.get("pending_admin_user_id")
        final_username = session.get("pending_admin_user", "admin")
        new_pw_hash = session.get("pending_admin_new_pw_hash")
        clear_flag = bool(session.get("pending_admin_clear_flag"))
        next_url = session.get("pending_admin_next") or url_for("index")

        if admin_user_id:
            if new_pw_hash:
                db.execute(
                    """
                    UPDATE users
                    SET name = ?, password_hash = ?, must_change_creds = 0
                    WHERE id = ? AND role = 'admin'
                    """,
                    (final_username, new_pw_hash, int(admin_user_id)),
                )
            elif clear_flag:
                db.execute(
                    """
                    UPDATE users
                    SET name = ?, must_change_creds = 0
                    WHERE id = ? AND role = 'admin'
                    """,
                    (final_username, int(admin_user_id)),
                )
            db.commit()

        session.clear()
        session.permanent = False
        session["is_admin"] = True
        session["user_name"] = final_username
        session["user_email"] = admin_email
        session["user_role"] = "admin"
        flash("2-Step Verification complete. Logged in as Administrator.", "success")
        return redirect(next_url)

    return render_template("admin_verify_otp.html", email=admin_email)


@app.route("/logout", methods=["GET", "POST"])
@app.route("/admin/logout", methods=["GET", "POST"])
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("student_login"))


@app.route("/")
def index():
    db = get_db()
    album_photos = db.execute(
        "SELECT * FROM campus_album ORDER BY id DESC"
    ).fetchall()

    # Public front page when visitor is not logged in
    if not is_authenticated():
        public_notices = db.execute(
            """
            SELECT title, message, created_at
            FROM notices
            WHERE audience_type = 'ALL'
            ORDER BY id DESC
            LIMIT 4
            """
        ).fetchall()
        return render_template(
            "landing.html",
            album_photos=album_photos,
            public_notices=public_notices,
        )

    role = current_role()
    student_email = (session.get("user_email") or "").strip().lower()
    student_course_id = session.get("course_id")
    student_semester = session.get("semester")
    is_scoped_student = (
        role == "student" and bool(student_course_id) and bool(student_semester)
    )

    courses = db.execute("SELECT * FROM courses ORDER BY code ASC").fetchall()
    all_subjects = db.execute(
        """
        SELECT s.*, c.code AS course_code
        FROM subjects s
        JOIN courses c ON s.course_id = c.id
        ORDER BY c.code ASC, s.semester ASC, s.is_optional ASC, s.name ASC
        """
    ).fetchall()
    students_list = db.execute(
        """
        SELECT u.id, u.register_no, u.name, u.email, u.course_id, u.semester,
               c.code AS course_code
        FROM users u
        LEFT JOIN courses c ON u.course_id = c.id
        WHERE u.role = 'student'
        ORDER BY u.name ASC
        """
    ).fetchall()

    if is_scoped_student:
        notices = db.execute(
            """
            SELECT n.*, c.code AS course_code
            FROM notices n
            LEFT JOIN courses c ON n.course_id = c.id
            WHERE n.audience_type = 'ALL'
               OR (n.audience_type = 'COURSE' AND n.course_id = ?)
               OR (n.audience_type = 'COURSE_SEM' AND n.course_id = ? AND n.semester = ?)
            ORDER BY n.created_at DESC, n.id DESC
            """,
            (student_course_id, student_course_id, student_semester),
        ).fetchall()
    else:
        notices = db.execute(
            """
            SELECT n.*, c.code AS course_code
            FROM notices n
            LEFT JOIN courses c ON n.course_id = c.id
            ORDER BY n.created_at DESC, n.id DESC
            """
        ).fetchall()

    if role == "student":
        marks = db.execute(
            """
            SELECT m.*, c.code AS course_code
            FROM internal_marks m
            JOIN courses c ON m.course_id = c.id
            WHERE m.student_email = ?
            ORDER BY m.id DESC
            """,
            (student_email,),
        ).fetchall()
        attendance_rows = db.execute(
            """
            SELECT a.*, c.code AS course_code
            FROM attendance_records a
            JOIN courses c ON a.course_id = c.id
            WHERE a.student_email = ?
            ORDER BY a.id DESC
            """,
            (student_email,),
        ).fetchall()
        raw_results = db.execute(
            """
            SELECT sr.*, c.code AS course_code
            FROM semester_results sr
            JOIN courses c ON sr.course_id = c.id
            WHERE sr.student_email = ?
            ORDER BY sr.semester ASC, sr.id ASC
            """,
            (student_email,),
        ).fetchall()
    else:
        marks = db.execute(
            """
            SELECT m.*, c.code AS course_code
            FROM internal_marks m
            JOIN courses c ON m.course_id = c.id
            ORDER BY m.id DESC
            """
        ).fetchall()
        attendance_rows = db.execute(
            """
            SELECT a.*, c.code AS course_code
            FROM attendance_records a
            JOIN courses c ON a.course_id = c.id
            ORDER BY a.id DESC
            """
        ).fetchall()
        raw_results = db.execute(
            """
            SELECT sr.*, c.code AS course_code
            FROM semester_results sr
            JOIN courses c ON sr.course_id = c.id
            ORDER BY sr.id DESC
            """
        ).fetchall()

    grouped_results_map = {}
    for r in raw_results:
        key = (r["register_no"] or r["student_email"], r["course_code"], r["semester"])
        if key not in grouped_results_map:
            grouped_results_map[key] = {
                "register_no": r["register_no"],
                "student_email": r["student_email"],
                "course_code": r["course_code"],
                "semester": r["semester"],
                "rows": [],
                "total_credits": 0.0,
                "weighted_points": 0.0,
                "all_pass": True,
            }
        grp = grouped_results_map[key]
        grp["rows"].append(r)
        cred = float(r["credits"] or 0.0)
        gp = float(r["grade_point"] or 0.0)
        grp["total_credits"] += cred
        grp["weighted_points"] += cred * gp
        if (r["status"] or "").upper() != "PASS":
            grp["all_pass"] = False

    semester_result_groups = []
    for grp in grouped_results_map.values():
        sgpa = (
            round(grp["weighted_points"] / grp["total_credits"], 2)
            if grp["total_credits"] > 0
            else 0.0
        )
        grp["sgpa"] = sgpa
        grp["overall_status"] = "PASS" if grp["all_pass"] and grp["rows"] else "FAIL"
        semester_result_groups.append(grp)

    if is_scoped_student:
        fees = db.execute(
            """
            SELECT f.*, c.code AS course_code
            FROM fee_items f
            LEFT JOIN courses c ON f.course_id = c.id
            WHERE (f.course_id IS NULL OR f.course_id = ?)
              AND (f.semester IS NULL OR f.semester = '' OR f.semester = ?)
            ORDER BY f.id DESC
            """,
            (student_course_id, student_semester),
        ).fetchall()
    else:
        fees = db.execute(
            """
            SELECT f.*, c.code AS course_code
            FROM fee_items f
            LEFT JOIN courses c ON f.course_id = c.id
            ORDER BY f.id DESC
            """
        ).fetchall()

    paid_fee_ids = set()
    if student_email and not is_admin_logged_in():
        paid_rows = db.execute(
            "SELECT fee_id FROM fee_payments WHERE student_email = ?",
            (student_email,),
        ).fetchall()
        paid_fee_ids = {r["fee_id"] for r in paid_rows}

    return render_template(
        "index.html",
        courses=courses,
        all_subjects=all_subjects,
        students_list=students_list,
        notices=notices,
        marks=marks,
        attendance_rows=attendance_rows,
        semester_result_groups=semester_result_groups,
        fees=fees,
        paid_fee_ids=paid_fee_ids,
        is_scoped_student=is_scoped_student,
        album_photos=album_photos,
    )


@app.route("/manage-album", methods=["GET", "POST"])
@institutional_required
def manage_album():
    db = get_db()
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        caption = (request.form.get("caption") or "").strip()
        category = (request.form.get("category") or "Campus Life").strip()
        photo = request.files.get("photo")

        if not title or not photo or not photo.filename:
            flash("Photo title and image file are required.", "error")
            return redirect(url_for("manage_album"))

        ext = photo.filename.rsplit(".", 1)[1].lower() if "." in photo.filename else ""
        if ext not in {"png", "jpg", "jpeg", "webp"}:
            flash("Please upload a valid image (PNG, JPG, JPEG, or WEBP).", "error")
            return redirect(url_for("manage_album"))

        stored_name = f"album_{uuid.uuid4().hex}.{ext}"
        os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
        photo.save(os.path.join(app.config["UPLOAD_FOLDER"], stored_name))

        db.execute(
            """
            INSERT INTO campus_album (title, caption, category, image_path, uploaded_by_name, uploaded_by_role)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                title,
                caption or None,
                category,
                stored_name,
                session.get("user_name") or "Staff",
                (current_role() or "staff").upper(),
            ),
        )
        db.commit()
        flash(f"Photo '{title}' published to the College Album!", "success")
        return redirect(url_for("manage_album"))

    photos = db.execute("SELECT * FROM campus_album ORDER BY id DESC").fetchall()
    return render_template("manage_album.html", photos=photos)


@app.route("/manage-album/delete/<int:photo_id>", methods=["POST"])
@institutional_required
def delete_album_photo(photo_id: int):
    db = get_db()
    row = db.execute(
        "SELECT image_path FROM campus_album WHERE id = ?", (photo_id,)
    ).fetchone()
    if row:
        safe_name = os.path.basename(row["image_path"])
        full_path = os.path.join(app.config["UPLOAD_FOLDER"], safe_name)
        if os.path.isfile(full_path):
            try:
                os.remove(full_path)
            except OSError:
                pass
        db.execute("DELETE FROM campus_album WHERE id = ?", (photo_id,))
        db.commit()
        flash("Album photo removed.", "success")
    return redirect(url_for("manage_album"))


@app.route("/admin/add-internal", methods=["POST"])
@admin_required
def admin_add_internal():
    db = get_db()
    register_no = (request.form.get("register_no") or "").strip().upper()
    student_name = (request.form.get("student_name") or "").strip()
    course_id_raw = (request.form.get("course_id") or "").strip()
    semester = (request.form.get("semester") or "").strip()
    subject_name = (request.form.get("subject_name") or "").strip()
    marks_raw = (request.form.get("marks_obtained") or "").strip()
    max_raw = (request.form.get("max_marks") or "50").strip()

    student = resolve_student_record(db, register_no=register_no, student_name=student_name)
    resolved_reg = student["register_no"] if student else register_no
    resolved_email = student["email"] if student else f"{(resolved_reg or 'student').lower()}@campus.local"
    course_id = int(course_id_raw) if course_id_raw.isdigit() else (student["course_id"] if student else None)
    sem_val = semester if semester in SEMESTER_OPTIONS else (student["semester"] if student else None)

    try:
        marks_val = float(marks_raw)
        max_val = float(max_raw)
    except ValueError:
        marks_val = -1
        max_val = 0

    if (
        not resolved_reg
        or not course_id
        or sem_val not in SEMESTER_OPTIONS
        or not subject_name
        or marks_val < 0
        or max_val <= 0
    ):
        flash("Enter a valid Register No, Course, Semester, Subject, and Marks.", "error")
        return redirect(url_for("index"))

    db.execute(
        """
        INSERT INTO internal_marks (register_no, student_email, course_id, semester, subject_name, marks_obtained, max_marks)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (resolved_reg, resolved_email, course_id, sem_val, subject_name, marks_val, max_val),
    )
    db.commit()
    flash(f"Internal marks saved for {resolved_reg}.", "success")
    return redirect(url_for("index"))


@app.route("/admin/add-attendance", methods=["POST"])
@admin_required
def admin_add_attendance():
    db = get_db()
    register_no = (request.form.get("register_no") or "").strip().upper()
    student_name = (request.form.get("student_name") or "").strip()
    course_id_raw = (request.form.get("course_id") or "").strip()
    semester = (request.form.get("semester") or "").strip()
    subject_name = (request.form.get("subject_name") or "").strip()
    attended_raw = (request.form.get("attended_classes") or "").strip()
    total_raw = (request.form.get("total_classes") or "").strip()

    student = resolve_student_record(db, register_no=register_no, student_name=student_name)
    resolved_reg = student["register_no"] if student else register_no
    resolved_email = student["email"] if student else f"{(resolved_reg or 'student').lower()}@campus.local"
    course_id = int(course_id_raw) if course_id_raw.isdigit() else (student["course_id"] if student else None)
    sem_val = semester if semester in SEMESTER_OPTIONS else (student["semester"] if student else None)

    if (
        not resolved_reg
        or not course_id
        or sem_val not in SEMESTER_OPTIONS
        or not subject_name
        or not attended_raw.isdigit()
        or not total_raw.isdigit()
        or int(total_raw) <= 0
    ):
        flash("Enter a valid Register No, Course, Semester, Subject, and Classes.", "error")
        return redirect(url_for("index"))

    db.execute(
        """
        INSERT INTO attendance_records (register_no, student_email, course_id, semester, subject_name, attended_classes, total_classes)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            resolved_reg,
            resolved_email,
            course_id,
            sem_val,
            subject_name,
            int(attended_raw),
            int(total_raw),
        ),
    )
    db.commit()
    flash(f"Attendance saved for {resolved_reg}.", "success")
    return redirect(url_for("index"))


@app.route("/admin/add-fee", methods=["POST"])
@admin_required
def admin_add_fee():
    db = get_db()
    title = (request.form.get("title") or "").strip()
    fee_category = (request.form.get("fee_category") or "").strip()
    amount_raw = (request.form.get("amount") or "").strip()
    course_id_raw = (request.form.get("course_id") or "").strip()
    semester = (request.form.get("semester") or "").strip()
    due_date = (request.form.get("due_date") or "").strip()

    try:
        amount_val = float(amount_raw)
    except ValueError:
        amount_val = 0

    if not title or fee_category not in FEE_CATEGORIES or amount_val <= 0:
        flash("Please provide fee title, category (University/Exam/Event), and valid amount.", "error")
        return redirect(url_for("index"))

    course_id = int(course_id_raw) if course_id_raw.isdigit() else None
    sem_val = semester if semester in SEMESTER_OPTIONS else None

    db.execute(
        """
        INSERT INTO fee_items (title, fee_category, amount, course_id, semester, due_date, admin_email)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (title, fee_category, amount_val, course_id, sem_val, due_date or None, "Admin"),
    )
    db.commit()
    flash(f"{fee_category} item added.", "success")
    return redirect(url_for("index"))


@app.route("/admin/add-semester-result", methods=["POST"])
@admin_required
def admin_add_semester_result():
    db = get_db()
    register_no = (request.form.get("register_no") or "").strip().upper()
    student_name = (request.form.get("student_name") or "").strip()
    course_id_raw = (request.form.get("course_id") or "").strip()
    semester = (request.form.get("semester") or "").strip()
    subject_code = (request.form.get("subject_code") or "").strip().upper()
    subject_name = (request.form.get("subject_name") or "").strip()
    letter_grade = (request.form.get("letter_grade") or "A").strip().upper()
    status = (request.form.get("status") or "PASS").strip().upper()

    student = resolve_student_record(db, register_no=register_no, student_name=student_name)
    resolved_reg = student["register_no"] if student else register_no
    resolved_email = student["email"] if student else f"{(resolved_reg or 'student').lower()}@campus.local"
    course_id = int(course_id_raw) if course_id_raw.isdigit() else (student["course_id"] if student else None)
    sem_val = semester if semester in SEMESTER_OPTIONS else (student["semester"] if student else None)

    try:
        credits = float((request.form.get("credits") or "4").strip())
        grade_point = float((request.form.get("grade_point") or "8").strip())
    except ValueError:
        credits = 0
        grade_point = -1

    if (
        not resolved_reg
        or not course_id
        or sem_val not in SEMESTER_OPTIONS
        or not subject_name
        or credits <= 0
        or grade_point < 0
    ):
        flash("Please enter valid Register No, Course, Semester, and Subject result details.", "error")
        return redirect(url_for("index"))

    if status not in ("PASS", "FAIL"):
        status = "FAIL" if letter_grade in ("F", "AB") or grade_point == 0 else "PASS"

    db.execute(
        """
        INSERT INTO semester_results (
            register_no, student_email, course_id, semester, subject_code, subject_name,
            credits, grade_point, letter_grade, status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            resolved_reg,
            resolved_email,
            course_id,
            sem_val,
            subject_code or None,
            subject_name,
            credits,
            grade_point,
            letter_grade,
            status,
        ),
    )
    db.commit()
    flash(f"Semester result row saved for {resolved_reg}.", "success")
    return redirect(url_for("index"))


@app.route("/fees/pay/<int:fee_id>", methods=["POST"])
@login_required
def pay_fee(fee_id: int):
    if is_admin_logged_in():
        flash("Administrators cannot pay student fees.", "error")
        return redirect(url_for("index"))

    db = get_db()
    student_email = (session.get("user_email") or "").strip().lower()
    student_name = session.get("user_name") or "Student"

    fee = db.execute("SELECT id, title FROM fee_items WHERE id = ?", (fee_id,)).fetchone()
    if not fee:
        flash("Fee item not found.", "error")
        return redirect(url_for("index"))

    existing = db.execute(
        "SELECT receipt_no FROM fee_payments WHERE fee_id = ? AND student_email = ?",
        (fee_id, student_email),
    ).fetchone()
    receipt_no = (
        existing["receipt_no"]
        if existing and existing["receipt_no"]
        else f"GFGCB-{fee_id}-{secrets.token_hex(3).upper()}"
    )

    now_str = datetime.now().strftime("%d-%m-%Y %I:%M:%S %p")
    db.execute(
        """
        INSERT INTO fee_payments (fee_id, student_email, student_name, receipt_no, paid_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(fee_id, student_email) DO UPDATE SET
            receipt_no = COALESCE(fee_payments.receipt_no, excluded.receipt_no)
        """,
        (fee_id, student_email, student_name, receipt_no, now_str),
    )
    db.commit()
    flash(f"Payment completed for '{fee['title']}'. Receipt No: {receipt_no}", "success")
    return redirect(url_for("index"))


@app.route("/fees/receipt/<int:fee_id>")
@login_required
def download_fee_receipt(fee_id: int):
    db = get_db()
    student_email = (session.get("user_email") or "").strip().lower()

    row = db.execute(
        """
        SELECT fp.student_name, fp.student_email, fp.receipt_no, fp.paid_at,
               fi.title, fi.fee_category, fi.amount, fi.semester,
               c.code AS course_code
        FROM fee_payments fp
        JOIN fee_items fi ON fp.fee_id = fi.id
        LEFT JOIN courses c ON fi.course_id = c.id
        WHERE fp.fee_id = ? AND fp.student_email = ?
        """,
        (fee_id, student_email),
    ).fetchone()

    if not row:
        flash("Payment receipt not found for your account.", "error")
        return redirect(url_for("index"))

    reg_no = session.get("register_no") or "N/A"
    course_sem = f"{row['course_code'] or 'All Courses'} / {row['semester'] or 'All Semesters'}"
    system_dt = datetime.now().strftime("%d-%m-%Y %I:%M:%S %p")
    paid_dt = str(row["paid_at"] or system_dt)

    pdf_bytes = build_official_receipt_pdf(
        receipt_no=row["receipt_no"] or f"GFGCB-{fee_id}",
        recipient_name=row["student_name"],
        register_no=reg_no,
        course_sem=course_sem,
        event_reason=row["title"],
        fee_category=row["fee_category"],
        amount_inr=float(row["amount"]),
        date_time_str=paid_dt,
    )

    filename = f"receipt_{row['receipt_no'] or fee_id}.pdf"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.route("/pyq-hub")
@login_required
def pyq_hub():
    db = get_db()
    role = current_role()
    student_course_id = session.get("course_id")
    student_semester = session.get("semester")
    is_scoped_student = (
        role == "student" and bool(student_course_id) and bool(student_semester)
    )

    q = (request.args.get("q") or "").strip()
    course_filter = (request.args.get("course_id") or "").strip()
    semester_filter = (request.args.get("semester") or "").strip()
    subject_id = (request.args.get("subject_id") or "").strip()
    res_type = (request.args.get("type") or "").strip()
    year = (request.args.get("year") or "").strip()

    courses = db.execute("SELECT * FROM courses ORDER BY code ASC").fetchall()

    if is_scoped_student:
        subjects = db.execute(
            """
            SELECT s.*, c.code AS course_code, c.name AS course_name
            FROM subjects s
            JOIN courses c ON s.course_id = c.id
            WHERE s.course_id = ? AND s.semester = ?
            ORDER BY s.is_optional ASC, s.name ASC
            """,
            (student_course_id, student_semester),
        ).fetchall()
    else:
        subj_sql = """
            SELECT s.*, c.code AS course_code, c.name AS course_name
            FROM subjects s
            JOIN courses c ON s.course_id = c.id
            WHERE 1=1
        """
        subj_params = []
        if course_filter.isdigit():
            subj_sql += " AND s.course_id = ?"
            subj_params.append(int(course_filter))
        if semester_filter in SEMESTER_OPTIONS:
            subj_sql += " AND s.semester = ?"
            subj_params.append(semester_filter)
        subj_sql += " ORDER BY c.code ASC, s.semester ASC, s.is_optional ASC, s.name ASC"
        subjects = db.execute(subj_sql, subj_params).fetchall()

    years_rows = db.execute(
        "SELECT DISTINCT year FROM resources WHERE year IS NOT NULL ORDER BY year DESC"
    ).fetchall()
    years = [row["year"] for row in years_rows]

    query = """
        SELECT
            r.*,
            s.name AS subject_name,
            s.code AS subject_code,
            s.semester AS subject_semester,
            s.course_id AS subject_course_id,
            s.is_optional AS subject_is_optional,
            c.code AS course_code,
            c.name AS course_name
        FROM resources r
        JOIN subjects s ON r.subject_id = s.id
        JOIN courses c ON s.course_id = c.id
        WHERE 1=1
    """
    params = []

    if is_scoped_student:
        query += " AND s.course_id = ? AND s.semester = ?"
        params.extend([student_course_id, student_semester])
    else:
        if course_filter.isdigit():
            query += " AND s.course_id = ?"
            params.append(int(course_filter))
        if semester_filter in SEMESTER_OPTIONS:
            query += " AND s.semester = ?"
            params.append(semester_filter)

    if q:
        like_q = f"%{q}%"
        query += """
            AND (
                r.title LIKE ?
                OR r.description LIKE ?
                OR r.original_filename LIKE ?
                OR s.name LIKE ?
                OR s.code LIKE ?
                OR c.code LIKE ?
            )
        """
        params.extend([like_q, like_q, like_q, like_q, like_q, like_q])

    if subject_id.isdigit():
        query += " AND r.subject_id = ?"
        params.append(int(subject_id))

    if res_type in ("Notes", "PYQ"):
        query += " AND r.resource_type = ?"
        params.append(res_type)

    if year.isdigit():
        query += " AND r.year = ?"
        params.append(int(year))

    query += " ORDER BY r.created_at DESC, r.id DESC"
    resources = db.execute(query, params).fetchall()

    return render_template(
        "pyq_hub.html",
        resources=resources,
        subjects=subjects,
        courses=courses,
        years=years,
        is_scoped_student=is_scoped_student,
        filters={
            "q": q,
            "course_id": course_filter,
            "semester": semester_filter,
            "subject_id": subject_id,
            "type": res_type,
            "year": year,
        },
    )


@app.route("/manage-staff", methods=["GET", "POST"])
@admin_required
def manage_staff():
    db = get_db()
    if request.method == "POST":
        form_action = (request.form.get("form_action") or "save_staff").strip()

        if form_action == "add_admin":
            admin_username = (request.form.get("admin_username") or "").strip()
            admin_email = (request.form.get("admin_email") or "").strip().lower()
            admin_password = request.form.get("admin_password") or ""
            force_change = 1 if request.form.get("force_change_on_login") == "1" else 0

            if not admin_username or not admin_email or len(admin_password) < 6:
                flash(
                    "Provide Admin Username, Email, and Password (6+ characters).",
                    "error",
                )
            else:
                db.execute(
                    """
                    INSERT INTO users (name, email, password_hash, role, is_verified, must_change_creds)
                    VALUES (?, ?, ?, 'admin', 1, ?)
                    ON CONFLICT(email) DO UPDATE SET
                        name = excluded.name,
                        password_hash = excluded.password_hash,
                        role = 'admin',
                        is_verified = 1,
                        must_change_creds = excluded.must_change_creds
                    """,
                    (
                        admin_username,
                        admin_email,
                        generate_password_hash(admin_password),
                        force_change,
                    ),
                )
                db.commit()
                flash(f"Admin account '{admin_username}' saved.", "success")
                return redirect(url_for("manage_staff"))

        elif form_action == "update_admin":
            target_id_raw = (request.form.get("admin_id") or "").strip()
            new_username = (request.form.get("new_username") or "").strip()
            new_password = request.form.get("new_password") or ""
            force_change = 1 if request.form.get("force_change_on_login") == "1" else 0

            if not target_id_raw.isdigit() or not new_username:
                flash("Select a valid Admin and enter a username.", "error")
            elif new_password and len(new_password) < 6:
                flash("If changing password, it must be at least 6 characters.", "error")
            else:
                target_id = int(target_id_raw)
                if new_password:
                    db.execute(
                        """
                        UPDATE users
                        SET name = ?, password_hash = ?, must_change_creds = ?
                        WHERE id = ? AND role = 'admin'
                        """,
                        (
                            new_username,
                            generate_password_hash(new_password),
                            force_change,
                            target_id,
                        ),
                    )
                else:
                    db.execute(
                        """
                        UPDATE users
                        SET name = ?, must_change_creds = ?
                        WHERE id = ? AND role = 'admin'
                        """,
                        (new_username, force_change, target_id),
                    )
                db.commit()
                flash(f"Updated Admin '{new_username}'.", "success")
                return redirect(url_for("manage_staff"))

        else:
            name = (request.form.get("name") or "").strip()
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""
            role = (request.form.get("role") or "").strip().lower()

            if not name or not email or len(password) < 6 or role not in STAFF_ROLES:
                flash(
                    "Provide Name, Email, Password (6+ chars), and Role (staff / hod / principal).",
                    "error",
                )
            else:
                pw_hash = generate_password_hash(password)
                db.execute(
                    """
                    INSERT INTO users (name, email, password_hash, role, is_verified)
                    VALUES (?, ?, ?, ?, 1)
                    ON CONFLICT(email) DO UPDATE SET
                        name = excluded.name,
                        password_hash = excluded.password_hash,
                        role = excluded.role,
                        is_verified = 1
                    """,
                    (name, email, pw_hash, role),
                )
                db.commit()
                flash(
                    f"Saved {role.upper()} account ({name} — {email}).",
                    "success",
                )
                return redirect(url_for("manage_staff"))

    staff_list = db.execute(
        """
        SELECT id, name, email, role
        FROM users
        WHERE role IN ('staff', 'hod', 'principal')
        ORDER BY role ASC, name ASC
        """
    ).fetchall()

    admin_list = db.execute(
        """
        SELECT id, name, email, must_change_creds
        FROM users
        WHERE role = 'admin'
        ORDER BY id DESC
        """
    ).fetchall()

    return render_template(
        "manage_staff.html",
        staff_list=staff_list,
        admin_list=admin_list,
    )


@app.route("/admin/students", methods=["GET", "POST"])
@admin_required
def admin_students():
    db = get_db()
    if request.method == "POST":
        action = (request.form.get("action") or "").strip()
        student_id_raw = (request.form.get("student_id") or "").strip()
        if not student_id_raw.isdigit():
            flash("Invalid student selection.", "error")
            return redirect(url_for("admin_students"))

        student_id = int(student_id_raw)
        if action == "suspend":
            duration_type = (request.form.get("duration_type") or "permanent").strip()
            days_raw = (request.form.get("days") or "0").strip()
            now = int(time.time())

            if duration_type == "temporary" and days_raw.isdigit() and int(days_raw) > 0:
                until_ts = now + (int(days_raw) * 86400)
                db.execute(
                    "UPDATE users SET is_suspended = 1, suspended_until = ? WHERE id = ? AND role = 'student'",
                    (until_ts, student_id),
                )
                flash(f"Student suspended for {days_raw} day(s).", "success")
            else:
                db.execute(
                    "UPDATE users SET is_suspended = 1, suspended_until = NULL WHERE id = ? AND role = 'student'",
                    (student_id,),
                )
                flash("Student permanently suspended.", "success")
            db.commit()
        elif action == "unsuspend":
            db.execute(
                "UPDATE users SET is_suspended = 0, suspended_until = NULL WHERE id = ? AND role = 'student'",
                (student_id,),
            )
            db.commit()
            flash("Student suspension lifted.", "success")

        return redirect(url_for("admin_students"))

    students = db.execute(
        """
        SELECT u.id, u.register_no, u.name, u.email, u.semester, u.is_suspended, u.suspended_until,
               c.code AS course_code
        FROM users u
        LEFT JOIN courses c ON u.course_id = c.id
        WHERE u.role = 'student'
        ORDER BY u.id DESC
        """
    ).fetchall()
    return render_template("admin_students.html", students=students, now_ts=int(time.time()))


@app.route("/add-course", methods=["GET", "POST"])
@institutional_required
def add_course():
    db = get_db()
    if request.method == "POST":
        code = (request.form.get("code") or "").strip().upper()
        name = (request.form.get("name") or "").strip()
        total_sem_raw = (request.form.get("total_semesters") or "6").strip()
        total_semesters = int(total_sem_raw) if total_sem_raw.isdigit() else 6

        if not code or not name:
            flash("Course code and course name are required.", "error")
        else:
            try:
                db.execute(
                    "INSERT INTO courses (code, name, total_semesters) VALUES (?, ?, ?)",
                    (code, name, total_semesters),
                )
                db.commit()
                flash(f"Course '{code} — {name}' added.", "success")
                return redirect(url_for("add_course"))
            except sqlite3.IntegrityError:
                flash(f"Course '{code}' already exists.", "error")

    courses = db.execute("SELECT * FROM courses ORDER BY code ASC").fetchall()
    return render_template("add_course.html", courses=courses)


@app.route("/admin/delete-course/<int:course_id>", methods=["POST"])
@admin_required
def admin_delete_course(course_id: int):
    db = get_db()
    db.execute("DELETE FROM courses WHERE id = ?", (course_id,))
    db.commit()
    flash("Course deleted.", "success")
    return redirect(url_for("add_course"))


@app.route("/add-subject", methods=["GET", "POST"])
@institutional_required
def add_subject():
    db = get_db()
    courses = db.execute("SELECT * FROM courses ORDER BY code ASC").fetchall()

    if request.method == "POST":
        course_id_raw = (request.form.get("course_id") or "").strip()
        semester = (request.form.get("semester") or "").strip()
        name = (request.form.get("name") or "").strip()
        code = (request.form.get("code") or "").strip().upper()
        is_optional = 1 if request.form.get("is_optional") == "1" else 0

        if not course_id_raw.isdigit() or semester not in SEMESTER_OPTIONS or not name:
            flash("Course, Semester, and Subject Name are required.", "error")
            subjects = db.execute(
                """
                SELECT s.*, c.code AS course_code
                FROM subjects s
                JOIN courses c ON s.course_id = c.id
                ORDER BY c.code ASC, s.semester ASC, s.name ASC
                """
            ).fetchall()
            return render_template("add_subject.html", courses=courses, subjects=subjects)

        try:
            db.execute(
                "INSERT INTO subjects (course_id, name, code, semester, is_optional) VALUES (?, ?, ?, ?, ?)",
                (int(course_id_raw), name, code, semester, is_optional),
            )
            db.commit()
            flash(f"Subject '{name}' ({semester}) added.", "success")
            return redirect(url_for("add_subject"))
        except sqlite3.IntegrityError:
            flash("That subject already exists for this course and semester.", "error")

    subjects = db.execute(
        """
        SELECT s.*, c.code AS course_code
        FROM subjects s
        JOIN courses c ON s.course_id = c.id
        ORDER BY c.code ASC, s.semester ASC, s.name ASC
        """
    ).fetchall()
    return render_template("add_subject.html", courses=courses, subjects=subjects)


@app.route("/admin/delete-subject/<int:subject_id>", methods=["POST"])
@admin_required
def admin_delete_subject(subject_id: int):
    db = get_db()
    db.execute("DELETE FROM subjects WHERE id = ?", (subject_id,))
    db.commit()
    flash("Subject deleted.", "success")
    return redirect(url_for("add_subject"))


@app.route("/edit-subject/<int:subject_id>", methods=["GET", "POST"])
@institutional_required
def edit_subject(subject_id: int):
    db = get_db()
    subject = db.execute("SELECT * FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    courses = db.execute("SELECT * FROM courses ORDER BY code ASC").fetchall()

    if not subject:
        flash("Subject not found.", "error")
        return redirect(url_for("pyq_hub"))

    if request.method == "POST":
        course_id_raw = (request.form.get("course_id") or "").strip()
        semester = (request.form.get("semester") or "").strip()
        name = (request.form.get("name") or "").strip()
        code = (request.form.get("code") or "").strip().upper()
        is_optional = 1 if request.form.get("is_optional") == "1" else 0

        if not course_id_raw.isdigit() or semester not in SEMESTER_OPTIONS or not name:
            flash("Course, Semester, and Subject Name are required.", "error")
            return render_template("edit_subject.html", subject=subject, courses=courses)

        try:
            db.execute(
                """
                UPDATE subjects
                SET course_id = ?, name = ?, code = ?, semester = ?, is_optional = ?
                WHERE id = ?
                """,
                (int(course_id_raw), name, code, semester, is_optional, subject_id),
            )
            db.commit()
            flash(f"Subject '{name}' updated.", "success")
            return redirect(url_for("pyq_hub"))
        except sqlite3.IntegrityError:
            flash("Duplicate subject for that course and semester.", "error")

    return render_template("edit_subject.html", subject=subject, courses=courses)


@app.route("/notices/new", methods=["GET", "POST"])
@institutional_required
def create_notice():
    db = get_db()
    courses = db.execute("SELECT * FROM courses ORDER BY code ASC").fetchall()

    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        message = (request.form.get("message") or "").strip()
        audience_type = (request.form.get("audience_type") or "ALL").strip()
        course_id_raw = (request.form.get("course_id") or "").strip()
        semester = (request.form.get("semester") or "").strip()

        if not title or not message:
            flash("Notice title and message are required.", "error")
            return render_template("create_notice.html", courses=courses)

        course_id = int(course_id_raw) if course_id_raw.isdigit() else None
        if audience_type == "ALL":
            course_id = None
            semester = None
        elif audience_type == "COURSE":
            if not course_id:
                flash("Select a course for course-level notices.", "error")
                return render_template("create_notice.html", courses=courses)
            semester = None
        elif audience_type == "COURSE_SEM":
            if not course_id or semester not in SEMESTER_OPTIONS:
                flash("Select both a course and a semester.", "error")
                return render_template("create_notice.html", courses=courses)
        else:
            audience_type = "ALL"
            course_id = None
            semester = None

        db.execute(
            """
            INSERT INTO notices (
                title, message, audience_type, course_id, semester, posted_by_role, posted_by_name
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                title,
                message,
                audience_type,
                course_id,
                semester,
                current_role(),
                session.get("user_name") or "Staff",
            ),
        )
        db.commit()
        flash("Notice published.", "success")
        return redirect(url_for("index"))

    return render_template("create_notice.html", courses=courses)


@app.route("/add", methods=["GET", "POST"])
@institutional_required
def add_resource():
    db = get_db()
    subjects = db.execute(
        """
        SELECT s.*, c.code AS course_code
        FROM subjects s
        JOIN courses c ON s.course_id = c.id
        ORDER BY c.code ASC, s.semester ASC, s.name ASC
        """
    ).fetchall()

    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        subject_id_raw = (request.form.get("subject_id") or "").strip()
        res_type = (request.form.get("resource_type") or "").strip()
        year_raw = (request.form.get("year") or "").strip()
        description = (request.form.get("description") or "").strip()
        resource_url = (request.form.get("resource_url") or "").strip()
        uploaded_file = request.files.get("file")

        if not title or not subject_id_raw.isdigit() or res_type not in ("Notes", "PYQ"):
            flash("Please provide a valid title, subject, and resource type (Notes or PYQ).", "error")
            return render_template("add_resource.html", subjects=subjects)

        has_file = bool(uploaded_file and uploaded_file.filename)
        has_url = bool(resource_url)
        if not has_file and not has_url:
            flash("Please upload a file OR paste a direct PDF link.", "error")
            return render_template("add_resource.html", subjects=subjects)

        subject_row = db.execute(
            "SELECT id FROM subjects WHERE id = ?", (int(subject_id_raw),)
        ).fetchone()
        if not subject_row:
            flash("Selected subject does not exist.", "error")
            return render_template("add_resource.html", subjects=subjects)

        year_val = int(year_raw) if year_raw.isdigit() else None
        stored_name = None
        clean_original = None

        if has_file:
            if not allowed_file(uploaded_file.filename):
                flash("Unsupported file type.", "error")
                return render_template("add_resource.html", subjects=subjects)

            clean_original = secure_filename(uploaded_file.filename) or "resource_file"
            ext = (
                clean_original.rsplit(".", 1)[1].lower()
                if "." in clean_original
                else "bin"
            )
            stored_name = f"{uuid.uuid4().hex}.{ext}"

            os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
            dest_path = os.path.join(app.config["UPLOAD_FOLDER"], stored_name)
            uploaded_file.save(dest_path)

        db.execute(
            """
            INSERT INTO resources (
                subject_id, title, resource_type, year, description, file_path, original_filename, resource_url
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                subject_row["id"],
                title,
                res_type,
                year_val,
                description,
                stored_name,
                clean_original,
                resource_url or None,
            ),
        )
        db.commit()

        flash("Resource added to PYQ Hub!", "success")
        return redirect(url_for("pyq_hub"))

    return render_template("add_resource.html", subjects=subjects)


@app.route("/upvote/<int:resource_id>", methods=["POST"])
@login_required
def upvote_resource(resource_id: int):
    db = get_db()
    db.execute(
        "UPDATE resources SET upvotes = upvotes + 1 WHERE id = ?",
        (resource_id,),
    )
    db.commit()
    return redirect(request.referrer or url_for("pyq_hub"))


@app.route("/delete/<int:resource_id>", methods=["POST"])
@admin_required
def delete_resource(resource_id: int):
    db = get_db()
    row = db.execute(
        "SELECT file_path FROM resources WHERE id = ?", (resource_id,)
    ).fetchone()
    if row:
        if row["file_path"]:
            safe_name = os.path.basename(row["file_path"])
            file_full_path = os.path.join(app.config["UPLOAD_FOLDER"], safe_name)
            if os.path.isfile(file_full_path):
                try:
                    os.remove(file_full_path)
                except OSError:
                    pass
        db.execute("DELETE FROM resources WHERE id = ?", (resource_id,))
        db.commit()
        flash("Resource deleted.", "success")
    else:
        flash("Resource not found.", "error")

    return redirect(request.referrer or url_for("pyq_hub"))


@app.route("/files/<path:filename>")
def serve_file(filename: str):
    safe_name = os.path.basename(filename)
    db = get_db()
    is_public_album = db.execute(
        "SELECT id FROM campus_album WHERE image_path = ?", (safe_name,)
    ).fetchone()
    if not is_public_album and not is_authenticated():
        flash("Please sign in to access this file.", "error")
        return redirect(url_for("student_login", next=request.path))
    full_path = os.path.join(app.config["UPLOAD_FOLDER"], safe_name)
    if not os.path.isfile(full_path):
        flash("Requested file was not found.", "error")
        return redirect(url_for("pyq_hub"))

    as_download = request.args.get("download") == "1"
    return send_from_directory(
        app.config["UPLOAD_FOLDER"],
        safe_name,
        as_attachment=as_download,
    )


# -------------------- AI HUB (Gemini API with Ollama fallback) --------------------
def _gemini_generate(prompt: str, api_key: str, model: str) -> str:
    """Call Gemini REST API using requests (works on Render without local Ollama)."""
    model_name = (model or "gemini-2.5-flash").strip()
    if model_name.startswith("models/"):
        model_name = model_name[len("models/"):]
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
    response = requests.post(
        endpoint,
        params={"key": api_key},
        headers={"Content-Type": "application/json"},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.3},
        },
        timeout=90,
    )
    response.raise_for_status()
    data = response.json()
    candidates = data.get("candidates") or []
    parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
    answer = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
    if not answer:
        raise RuntimeError("Gemini returned an empty response.")
    return answer


def _ollama_generate(prompt: str) -> str:
    """Call Gemini if GEMINI_API_KEY is set; otherwise fall back to local Ollama."""
    gemini_key = (app.config.get("GEMINI_API_KEY") or "").strip()
    if gemini_key:
        return _gemini_generate(prompt, gemini_key, app.config.get("GEMINI_MODEL") or "gemini-2.5-flash")
    endpoint = app.config["OLLAMA_URL"].rstrip("/") + "/api/generate"
    headers = {"Content-Type": "application/json"}
    if app.config["OLLAMA_API_KEY"]:
        headers["Authorization"] = "Bearer " + app.config["OLLAMA_API_KEY"]
    response = requests.post(
        endpoint,
        headers=headers,
        json={"model": app.config["OLLAMA_MODEL"], "prompt": prompt,
              "stream": False, "options": {"temperature": 0.3}},
        timeout=180,
    )
    response.raise_for_status()
    answer = (response.json().get("response") or "").strip()
    if not answer:
        raise RuntimeError("Ollama returned an empty response.")
    return answer


@app.route("/ai-hub")
@login_required
def ai_hub():
    active_model = (
        app.config["GEMINI_MODEL"]
        if app.config.get("GEMINI_API_KEY")
        else app.config["OLLAMA_MODEL"]
    )
    return render_template("ai_hub.html", ollama_model=active_model)



ALLOWED_SUMMARY_EXTS = {".pdf", ".docx", ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".rtf"}
MAX_SUMMARY_FILE_BYTES = 8 * 1024 * 1024  # 8 MB


def _extract_summary_file_text(file_storage) -> tuple[str, str]:
    """Extract text from uploaded PDF, DOCX, or text-based note files."""
    filename = (file_storage.filename or "").strip()
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_SUMMARY_EXTS:
        raise ValueError(
            "Unsupported file type. Allowed: PDF, DOCX, TXT, MD, CSV, TSV, JSON, LOG, RTF."
        )
    raw = file_storage.read(MAX_SUMMARY_FILE_BYTES + 1)
    if not raw:
        raise ValueError("Uploaded file is empty.")
    if len(raw) > MAX_SUMMARY_FILE_BYTES:
        raise ValueError("Uploaded file exceeds the 8 MB limit.")

    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError("PDF reader library (pypdf) is not installed.") from exc
        reader = PdfReader(io.BytesIO(raw))
        pages = []
        for idx, page in enumerate(reader.pages, 1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"[Page {idx}] {txt}")
        text = "\n\n".join(pages).strip()
        if not text:
            raise ValueError("Could not extract readable text from this PDF (it may be scanned/image-only).")
        return text, filename

    if ext == ".docx":
        try:
            import docx
        except ImportError as exc:
            raise RuntimeError("DOCX reader library (python-docx) is not installed.") from exc
        doc = docx.Document(io.BytesIO(raw))
        parts = [p.text.strip() for p in doc.paragraphs if (p.text or "").strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if (c.text or "").strip()]
                if cells:
                    parts.append(" | ".join(cells))
        text = "\n".join(parts).strip()
        if not text:
            raise ValueError("Could not extract readable text from this DOCX file.")
        return text, filename

    for enc in ("utf-8", "utf-16", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")

    if ext == ".rtf":
        text = re.sub(r"\{[^{}]*\}|\\[a-z]+\d* ?|[{}]", " ", text)
        text = re.sub(r"\s+", " ", text).strip()

    text = text.strip()
    if not text:
        raise ValueError("Uploaded file has no readable text.")
    return text, filename

@app.route("/ai-hub/ask", methods=["POST"])
@login_required
def ai_hub_ask():
    uploaded_file = request.files.get("notes_file") if request.files else None
    data = request.form if request.form else (request.get_json(silent=True) or {})
    feature = (data.get("feature") or "campus").strip().lower()
    question = (data.get("question") or "").strip()
    notes_text = (data.get("notes_text") or "").strip()
    source_label = "pasted text"
    if feature not in {"campus", "study", "performance", "attendance", "summary"}:
        return jsonify(ok=False, error="Unknown AI feature."), 400
    if feature == "summary":
        question = question or "Summarize these notes in simple English with clear bullet points and key takeaways."
        if uploaded_file and (uploaded_file.filename or "").strip():
            try:
                extracted_text, fname = _extract_summary_file_text(uploaded_file)
            except ValueError as exc:
                return jsonify(ok=False, error=str(exc)), 400
            except Exception as exc:
                return jsonify(ok=False, error="Could not read uploaded file: " + str(exc)[:200]), 400
            source_label = f"file ({fname})"
            notes_text = (extracted_text + ("\n\n" + notes_text if notes_text else "")).strip()
        if not notes_text:
            return jsonify(ok=False, error="Paste your notes or upload a PDF, DOCX, TXT, MD, CSV, JSON, LOG, or RTF file first."), 400
        if len(notes_text) > 60000:
            notes_text = notes_text[:60000] + "\n\n[Truncated to 60,000 characters for summarization.]"
    elif not question:
        return jsonify(ok=False, error="Please enter a question."), 400
    db = get_db()
    role = current_role()
    context = ""
    if feature == "campus":
        courses = db.execute("SELECT code, name, total_semesters FROM courses ORDER BY code").fetchall()
        subjects = db.execute("SELECT c.code, s.name, s.semester FROM subjects s JOIN courses c ON c.id=s.course_id ORDER BY c.code,s.semester,s.name LIMIT 100").fetchall()
        if role == "student":
            notices = db.execute("SELECT title, message, created_at FROM notices WHERE audience_type='ALL' OR (audience_type='COURSE' AND course_id=?) OR (audience_type='COURSE_SEM' AND course_id=? AND semester=?) ORDER BY id DESC LIMIT 10", (session.get('course_id'), session.get('course_id'), session.get('semester'))).fetchall()
        else:
            notices = db.execute("SELECT title, message, created_at FROM notices ORDER BY id DESC LIMIT 10").fetchall()
        context = "College portal data (use only this data; say when information is unavailable):\nCourses: " + str([dict(x) for x in courses]) + "\nSubjects: " + str([dict(x) for x in subjects]) + "\nNotices: " + str([dict(x) for x in notices])
    elif feature == "study":
        course_id = session.get("course_id") if role == "student" else None
        semester = session.get("semester") if role == "student" else None
        sql = "SELECT r.title,r.resource_type,r.year,r.description,s.name AS subject,s.semester,c.code AS course FROM resources r JOIN subjects s ON s.id=r.subject_id JOIN courses c ON c.id=s.course_id WHERE 1=1"
        params = []
        if course_id:
            sql += " AND s.course_id=?"; params.append(course_id)
        if semester:
            sql += " AND s.semester=?"; params.append(semester)
        sql += " ORDER BY r.created_at DESC LIMIT 60"
        resources = db.execute(sql, params).fetchall()
        context = "Available study resource catalogue (metadata only; do not claim to have read files): " + str([dict(x) for x in resources])
    elif feature in {"performance", "attendance"}:
        if role != "student":
            return jsonify(ok=False, error="This personal analysis is available from a student account only."), 403
        email = (session.get("user_email") or "").strip().lower()
        if feature == "performance":
            rows = db.execute("SELECT semester,subject_name,marks_obtained,max_marks FROM internal_marks WHERE lower(student_email)=? ORDER BY semester,subject_name", (email,)).fetchall()
            if not rows:
                return jsonify(ok=False, error="No internal marks are available in your account yet."), 404
            context = "Student's own internal marks only: " + str([dict(x) for x in rows]) + ". Analyze strengths and improvement areas. Do not invent marks or predict final grades."
        else:
            rows = db.execute("SELECT semester,subject_name,attended_classes,total_classes FROM attendance_records WHERE lower(student_email)=? ORDER BY semester,subject_name", (email,)).fetchall()
            if not rows:
                return jsonify(ok=False, error="No attendance records are available in your account yet."), 404
            computed = []
            for row in rows:
                total = max(int(row["total_classes"] or 0), 0)
                attended = max(int(row["attended_classes"] or 0), 0)
                pct = round(attended * 100 / total, 2) if total else 0
                needed = max(0, ceil((0.75 * total - attended) / 0.25)) if total and pct < 75 else 0
                computed.append({"semester": row["semester"], "subject": row["subject_name"], "attended": attended, "total": total, "percentage": pct, "classes_to_reach_75_percent": needed})
            context = "Computed attendance for the logged-in student only (75% target): " + str(computed) + ". Explain calculations and advise checking college rules."
    elif feature == "summary":
        context = f"Notes from {source_label} (summarize only this content): " + notes_text
    instructions = {
        "campus": "You are CampusConnect Pro's campus assistant. Answer simply using the supplied college portal context. If it is not present, say you cannot confirm it.",
        "study": "You are a patient BCA study tutor. Answer in simple exam-friendly English. Use the resource catalogue only to identify available resources; it does not contain the full contents of those files.",
        "performance": "You are an academic performance helper. Explain the student's own recorded marks, point out relative strengths and areas to improve, and give practical study suggestions. Do not shame the student.",
        "attendance": "You are an attendance helper. Explain the supplied attendance calculations clearly. The target shown is 75%; do not guarantee that college policy is identical.",
        "summary": "Summarize the supplied notes in clear, organized, simple English. Preserve their meaning and key terms. Use headings and bullet points; do not invent facts."
    }
    prompt = instructions[feature] + "\n\n" + context + "\n\nUser request: " + (question or "Summarize these notes.") + "\n\nAnswer:"
    try:
        answer = _ollama_generate(prompt)
        return jsonify(ok=True, answer=answer)
    except requests.exceptions.ConnectionError:
        return jsonify(ok=False, error="Cannot connect to the configured AI server. Check OLLAMA_URL and make sure the Ollama server is running and reachable."), 503
    except requests.exceptions.Timeout:
        return jsonify(ok=False, error="The local model took too long. Try a shorter question or restart Ollama."), 504
    except requests.exceptions.RequestException as exc:
        return jsonify(ok=False, error="Ollama request failed: " + str(exc)[:250]), 502
    except Exception as exc:
        provider = "Gemini" if app.config.get("GEMINI_API_KEY") else "Ollama"
        detail = str(exc)[:250]
        if app.config.get("GEMINI_API_KEY") and "key=" in detail:
            detail = "HTTP error from Gemini API (check GEMINI_API_KEY and GEMINI_MODEL)."
        return jsonify(ok=False, error=f"{provider} request failed: {detail}"), 502


init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)

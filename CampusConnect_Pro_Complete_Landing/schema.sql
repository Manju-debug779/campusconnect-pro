PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    total_semesters INTEGER NOT NULL DEFAULT 6
);

CREATE TABLE IF NOT EXISTS subjects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    code TEXT,
    semester TEXT NOT NULL,
    is_optional INTEGER NOT NULL DEFAULT 0,
    UNIQUE(course_id, name, semester),
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    register_no TEXT UNIQUE,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'student',
    course_id INTEGER,
    semester TEXT,
    is_verified INTEGER NOT NULL DEFAULT 0,
    is_suspended INTEGER NOT NULL DEFAULT 0,
    suspended_until INTEGER,
    otp_code TEXT,
    otp_expires_at INTEGER,
    FOREIGN KEY (course_id) REFERENCES courses(id)
);

CREATE TABLE IF NOT EXISTS resources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    resource_type TEXT NOT NULL CHECK(resource_type IN ('Notes', 'PYQ')),
    year INTEGER,
    description TEXT,
    file_path TEXT,
    original_filename TEXT,
    resource_url TEXT,
    upvotes INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    audience_type TEXT NOT NULL DEFAULT 'ALL',
    course_id INTEGER,
    semester TEXT,
    posted_by_role TEXT NOT NULL,
    posted_by_name TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS internal_marks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    register_no TEXT,
    student_email TEXT NOT NULL,
    course_id INTEGER NOT NULL,
    semester TEXT NOT NULL,
    subject_name TEXT NOT NULL,
    marks_obtained REAL NOT NULL,
    max_marks REAL NOT NULL DEFAULT 50,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS attendance_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    register_no TEXT,
    student_email TEXT NOT NULL,
    course_id INTEGER NOT NULL,
    semester TEXT NOT NULL,
    subject_name TEXT NOT NULL,
    attended_classes INTEGER NOT NULL DEFAULT 0,
    total_classes INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS fee_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    fee_category TEXT NOT NULL CHECK(fee_category IN ('University Fees', 'Exam Fees', 'Event Fees')),
    amount REAL NOT NULL,
    course_id INTEGER,
    semester TEXT,
    due_date TEXT,
    admin_email TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS fee_payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fee_id INTEGER NOT NULL,
    student_email TEXT NOT NULL,
    student_name TEXT NOT NULL,
    receipt_no TEXT,
    paid_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(fee_id, student_email),
    FOREIGN KEY (fee_id) REFERENCES fee_items(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS semester_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    register_no TEXT,
    student_email TEXT NOT NULL,
    course_id INTEGER NOT NULL,
    semester TEXT NOT NULL,
    subject_code TEXT,
    subject_name TEXT NOT NULL,
    credits REAL NOT NULL DEFAULT 4.0,
    grade_point REAL NOT NULL DEFAULT 0.0,
    letter_grade TEXT NOT NULL DEFAULT 'P',
    status TEXT NOT NULL DEFAULT 'PASS',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
);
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

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY NOT NULL,
    title TEXT NOT NULL,
    owner_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job_hr_access (
    job_id TEXT NOT NULL REFERENCES jobs(id),
    user_id TEXT NOT NULL,
    PRIMARY KEY (job_id, user_id)
);

CREATE TABLE IF NOT EXISTS candidate_profiles (
    candidate_id TEXT PRIMARY KEY NOT NULL,
    fields_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS applications (
    id TEXT PRIMARY KEY NOT NULL,
    candidate_id TEXT NOT NULL REFERENCES candidate_profiles(candidate_id),
    job_id TEXT NOT NULL REFERENCES jobs(id),
    owner_id TEXT NOT NULL,
    stage TEXT NOT NULL CHECK (stage IN (
        'screening', 'supplement', 'assessment', 'first_interview', 'final_interview',
        'negotiation', 'offer_pending', 'accepted', 'declined', 'closed'
    )),
    version INTEGER NOT NULL CHECK (version >= 0),
    next_action TEXT,
    updated_at TEXT NOT NULL,
    offer_json TEXT,
    summary_text TEXT,
    summary_origin TEXT CHECK (summary_origin IN ('api', 'replay', 'manual')),
    summary_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (summary_state IN ('pending', 'ready', 'failed')),
    UNIQUE (candidate_id, job_id)
);

CREATE TABLE IF NOT EXISTS application_snapshots (
    application_id TEXT NOT NULL REFERENCES applications(id),
    version INTEGER NOT NULL CHECK (version >= 0),
    fields_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (application_id, version)
);

CREATE TABLE IF NOT EXISTS application_history (
    application_id TEXT NOT NULL REFERENCES applications(id),
    version INTEGER NOT NULL CHECK (version >= 0),
    actor_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('candidate', 'hr', 'interviewer', 'manager')),
    action TEXT NOT NULL,
    from_stage TEXT,
    to_stage TEXT NOT NULL,
    at TEXT NOT NULL,
    note TEXT,
    requested_keys_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (application_id, version)
);

CREATE TABLE IF NOT EXISTS dashboard_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    revision INTEGER NOT NULL CHECK (revision >= 0)
);

INSERT OR IGNORE INTO dashboard_state (id, revision) VALUES (1, 0);

CREATE TABLE IF NOT EXISTS todos (
    application_id TEXT NOT NULL REFERENCES applications(id),
    kind TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    due_at TEXT,
    PRIMARY KEY (application_id, kind)
);

CREATE TABLE IF NOT EXISTS sync_events (
    id TEXT PRIMARY KEY NOT NULL,
    application_id TEXT NOT NULL REFERENCES applications(id),
    version INTEGER NOT NULL CHECK (version >= 0),
    platform TEXT NOT NULL CHECK (platform IN ('wecom', 'tencent')),
    mode TEXT NOT NULL CHECK (mode IN ('live', 'simulation')),
    state TEXT NOT NULL CHECK (state IN (
        'pending', 'sending', 'succeeded', 'failed', 'unknown', 'superseded'
    )),
    attempted_at TEXT,
    error_code TEXT,
    UNIQUE (application_id, version, platform)
);

CREATE TABLE IF NOT EXISTS write_receipts (
    actor_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    request_sha256 TEXT NOT NULL,
    response_json TEXT NOT NULL,
    PRIMARY KEY (actor_id, request_id)
);

CREATE TABLE IF NOT EXISTS drafts (
    id TEXT PRIMARY KEY NOT NULL,
    candidate_id TEXT NOT NULL,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    application_id TEXT REFERENCES applications(id),
    application_version INTEGER,
    version INTEGER NOT NULL CHECK (version >= 0),
    step TEXT NOT NULL CHECK (step IN (
        'queued', 'reading', 'extracting', 'questioning', 'review', 'error', 'confirmed'
    )),
    fields_json TEXT NOT NULL,
    questions_json TEXT NOT NULL,
    extraction_origin TEXT CHECK (extraction_origin IN ('api', 'replay', 'manual')),
    error_code TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK ((application_id IS NULL) = (application_version IS NULL))
);

CREATE TABLE IF NOT EXISTS ai_calls (
    id TEXT PRIMARY KEY NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('extract', 'question', 'summary')),
    model TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('live', 'replay')),
    state TEXT NOT NULL CHECK (state IN ('reserved', 'settled', 'unverified')),
    reserved_micro INTEGER NOT NULL CHECK (reserved_micro > 0),
    settled_micro INTEGER CHECK (settled_micro >= 0),
    input_tokens INTEGER CHECK (input_tokens >= 0),
    output_tokens INTEGER CHECK (output_tokens >= 0),
    elapsed_ms INTEGER CHECK (elapsed_ms >= 0),
    error_code TEXT,
    application_id TEXT,
    draft_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

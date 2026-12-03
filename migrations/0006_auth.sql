-- Auth 中心：用户、邮箱验证码、图形验证码、刷新令牌、登录事件。
CREATE TABLE IF NOT EXISTS rag.auth_users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email text NOT NULL,
    password_hash text NOT NULL,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS auth_users_email_uq ON rag.auth_users (lower(email));

CREATE TABLE IF NOT EXISTS rag.auth_email_codes (
    id text PRIMARY KEY,
    email text NOT NULL,
    purpose text NOT NULL,
    code_hash text NOT NULL,
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    attempts integer NOT NULL DEFAULT 0,
    request_ip text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS auth_email_codes_lookup_idx
    ON rag.auth_email_codes (email, purpose, created_at DESC);

CREATE TABLE IF NOT EXISTS rag.auth_captchas (
    id text PRIMARY KEY,
    code_hash text NOT NULL,
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    request_ip text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS auth_captchas_expiry_idx ON rag.auth_captchas (expires_at);

CREATE TABLE IF NOT EXISTS rag.auth_login_events (
    id bigserial PRIMARY KEY,
    email text NOT NULL,
    user_id uuid REFERENCES rag.auth_users(id) ON DELETE SET NULL,
    success boolean NOT NULL,
    reason text,
    request_ip text,
    user_agent text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS auth_login_events_lookup_idx
    ON rag.auth_login_events (email, success, created_at DESC);

CREATE TABLE IF NOT EXISTS rag.auth_refresh_tokens (
    id text PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES rag.auth_users(id) ON DELETE CASCADE,
    token_hash text NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    request_ip text,
    user_agent text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS auth_refresh_tokens_user_idx
    ON rag.auth_refresh_tokens (user_id, expires_at DESC);

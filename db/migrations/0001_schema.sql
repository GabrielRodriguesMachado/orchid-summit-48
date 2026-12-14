CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE merchants (user_id text PRIMARY KEY);
CREATE TABLE terminals (
    terminal_id text PRIMARY KEY, user_id text NOT NULL REFERENCES merchants (user_id), model text NOT NULL,
    connection_status text NOT NULL CHECK (connection_status IN ('online', 'offline')), last_seen_at timestamptz NOT NULL
);
CREATE TABLE transactions (
    transaction_id text PRIMARY KEY, user_id text NOT NULL REFERENCES merchants (user_id), terminal_id text REFERENCES terminals (terminal_id),
    amount numeric(12, 2) NOT NULL, payment_method text NOT NULL CHECK (payment_method IN ('credit', 'debit', 'pix')),
    status text NOT NULL CHECK (status IN ('approved', 'declined')), error_code text, card_last4 text, created_at timestamptz NOT NULL
);
CREATE TABLE receivables (
    receivable_id text PRIMARY KEY, user_id text NOT NULL REFERENCES merchants (user_id), transaction_id text REFERENCES transactions (transaction_id),
    sale_date date NOT NULL, expected_deposit_date date NOT NULL, amount numeric(12, 2) NOT NULL,
    status text NOT NULL CHECK (status IN ('scheduled', 'paid'))
);
CREATE TABLE pending_actions (
    user_id text PRIMARY KEY, action_id uuid NOT NULL UNIQUE, kind text NOT NULL CHECK (kind IN ('technical_visit')),
    reason text NOT NULL, request_id uuid NOT NULL, created_at timestamptz NOT NULL, expires_at timestamptz NOT NULL
);
CREATE TABLE service_requests (
    protocol text PRIMARY KEY, user_id text NOT NULL, action_id uuid NOT NULL UNIQUE, kind text NOT NULL CHECK (kind IN ('technical_visit')),
    reason text NOT NULL, status text NOT NULL DEFAULT 'requested' CHECK (status IN ('requested')), created_at timestamptz NOT NULL
);
CREATE TABLE rag_chunks (
    chunk_id uuid PRIMARY KEY, url text NOT NULL, title text NOT NULL, content text NOT NULL, collected_at date NOT NULL,
    embedding vector(1536) NOT NULL, lexemes tsvector GENERATED ALWAYS AS (to_tsvector('portuguese', content)) STORED
);
CREATE TABLE rag_meta (key text PRIMARY KEY, value text NOT NULL);
CREATE TABLE pii_vault (
    user_id text NOT NULL, marker text NOT NULL, pii_type text NOT NULL CHECK (pii_type IN ('cpf', 'cnpj', 'email', 'phone')),
    encrypted_value text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (user_id, marker)
);
CREATE TABLE conversations (
    conversation_id uuid PRIMARY KEY, user_id text NOT NULL, started_at timestamptz NOT NULL, last_activity_at timestamptz NOT NULL
);
CREATE INDEX conversations_user_idx ON conversations (user_id, last_activity_at DESC);
CREATE TABLE request_metrics (
    request_id uuid PRIMARY KEY, conversation_id uuid NOT NULL REFERENCES conversations (conversation_id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('chat', 'human_service', 'handoff_summary')), route text,
    created_at timestamptz NOT NULL DEFAULT now(), latency_ms integer NOT NULL, input_tokens integer NOT NULL, output_tokens integer NOT NULL,
    cost_usd numeric(12, 6), steps jsonb NOT NULL, events jsonb NOT NULL DEFAULT '{}',
    outcome text NOT NULL DEFAULT 'ok' CHECK (outcome IN ('ok', 'error'))
);
CREATE INDEX request_metrics_conversation_idx ON request_metrics (conversation_id);
CREATE INDEX request_metrics_created_idx ON request_metrics (created_at);
CREATE TABLE tickets (
    ticket_id text PRIMARY KEY, conversation_id uuid NOT NULL REFERENCES conversations (conversation_id) ON DELETE CASCADE,
    status text NOT NULL CHECK (status IN ('open', 'closed')), trigger text NOT NULL CHECK (trigger IN ('merchant_request', 'supervisor')),
    reason text NOT NULL, route text NOT NULL, agents text[] NOT NULL, language text NOT NULL CHECK (language IN ('pt', 'en', 'es')),
    opened_at timestamptz NOT NULL DEFAULT now(), closed_at timestamptz,
    close_action text CHECK (close_action IN ('close', 'expired')), operator_note text, summary text, closed_by text
);
CREATE UNIQUE INDEX tickets_one_open_idx ON tickets (conversation_id) WHERE status = 'open';
CREATE TABLE ticket_messages (
    message_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, ticket_id text NOT NULL REFERENCES tickets (ticket_id) ON DELETE CASCADE,
    author text NOT NULL CHECK (author IN ('merchant', 'operator', 'agent')), body text NOT NULL, operator_id text,
    created_at timestamptz NOT NULL DEFAULT now(), delivered_at timestamptz
);
CREATE INDEX ticket_messages_ticket_idx ON ticket_messages (ticket_id, message_id);
CREATE TABLE rate_limits (user_id text PRIMARY KEY, window_start timestamptz NOT NULL, requests integer NOT NULL);
CREATE TABLE idempotency_keys (
    user_id text NOT NULL, key text NOT NULL, body_hash text NOT NULL, response jsonb,
    created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (user_id, key)
);
CREATE TABLE audit_log (
    audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, actor text NOT NULL, role text NOT NULL CHECK (role IN ('merchant', 'operator', 'analyst', 'admin')),
    action text NOT NULL CHECK (action IN ('ticket_read', 'trace_read', 'merchant_erased', 'action_executed')),
    target text NOT NULL, request_id uuid, created_at timestamptz NOT NULL DEFAULT now()
);

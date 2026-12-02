-- Database Customer Service. Terpisah dari hub.sqlite3. Jangan dilayani lewat HTTP.
CREATE TABLE webhook_events (
  delivery_id TEXT PRIMARY KEY,
  idempotency_key TEXT UNIQUE,
  event_type TEXT NOT NULL,
  message_id TEXT,
  customer_id TEXT NOT NULL,       -- agar penghapusan per pelanggan mencakup semua event, termasuk yang diabaikan
  received_at INTEGER NOT NULL,
  outcome TEXT NOT NULL            -- queued | recorded | ignored | takeover
);
CREATE INDEX webhook_events_customer ON webhook_events(customer_id);
CREATE TABLE conversations (
  customer_id TEXT PRIMARY KEY,
  channel TEXT NOT NULL DEFAULT 'whatsapp',
  phone TEXT,
  mode TEXT NOT NULL DEFAULT 'ai' CHECK (mode IN ('ai','human_active','paused')),
  mode_reason TEXT,
  mode_actor TEXT,
  mode_changed_at INTEGER,
  last_inbound_at INTEGER,
  last_outbound_at INTEGER,
  needs_attention INTEGER NOT NULL DEFAULT 0,  -- 1 = admin perlu melihat percakapan ini
  attention_reason TEXT,
  attention_at INTEGER,
  created_at INTEGER NOT NULL
);
CREATE TABLE messages (
  message_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL REFERENCES conversations(customer_id) ON DELETE CASCADE,
  direction TEXT NOT NULL CHECK (direction IN ('inbound','outbound')),
  sender_type TEXT,
  message_type TEXT,
  content TEXT,
  has_media INTEGER NOT NULL DEFAULT 0,
  status TEXT,
  ts INTEGER NOT NULL,
  origin TEXT NOT NULL             -- webhook | history | ai
);
CREATE INDEX messages_customer_ts ON messages(customer_id, ts);
CREATE TABLE jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  message_id TEXT NOT NULL UNIQUE REFERENCES messages(message_id) ON DELETE CASCADE,
  customer_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN
    ('received','queued','processing','sent','skipped','failed')),
  reason TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  run_after INTEGER NOT NULL DEFAULT 0,
  lease_until INTEGER,
  model TEXT,
  llm_ms INTEGER,
  draft TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX jobs_status ON jobs(status, run_after);
CREATE TABLE outbound (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER UNIQUE REFERENCES jobs(id) ON DELETE SET NULL,
  customer_id TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  message_id TEXT,
  status TEXT NOT NULL CHECK (status IN ('sending','sent','ambiguous','failed')),
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX outbound_customer ON outbound(customer_id, created_at);
-- message.failed yang tiba sebelum respons API kita tercatat (id belum dikenal). Dicocokkan saat respons tiba.
CREATE TABLE failed_messages (
  message_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
-- Pesan keluar yang webhooknya tiba saat pengiriman AI sedang berlangsung. Asalnya belum terbukti.
CREATE TABLE pending_outbound (
  message_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE knowledge_docs (
  path TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  status TEXT NOT NULL,
  last_verified_at TEXT,
  source TEXT,
  owner TEXT,
  sha256 TEXT NOT NULL,
  indexed_at INTEGER NOT NULL
);
CREATE TABLE knowledge_chunks (
  chunk_id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL REFERENCES knowledge_docs(doc_id) ON DELETE CASCADE,
  heading TEXT NOT NULL,
  body TEXT NOT NULL,
  last_verified_at TEXT
);
CREATE VIRTUAL TABLE chunks_fts USING fts5(chunk_id UNINDEXED, heading, body, stems, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at INTEGER NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  customer_id TEXT,
  detail TEXT
);
CREATE TABLE checkpoints (
  name TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at INTEGER NOT NULL
);

-- v1.6 direct customer <-> shop messaging.
-- The FastAPI app also creates these tables automatically through Base.metadata.create_all.
CREATE TABLE IF NOT EXISTS conversations (
  id SERIAL PRIMARY KEY,
  customer_id INTEGER NOT NULL REFERENCES users(id),
  shop_id INTEGER NOT NULL REFERENCES shops(id),
  created_at TIMESTAMP DEFAULT NOW(),
  last_message_at TIMESTAMP DEFAULT NOW(),
  CONSTRAINT uq_conversation_customer_shop UNIQUE(customer_id, shop_id)
);
CREATE INDEX IF NOT EXISTS ix_conversations_customer_id ON conversations(customer_id);
CREATE INDEX IF NOT EXISTS ix_conversations_shop_id ON conversations(shop_id);
CREATE INDEX IF NOT EXISTS ix_conversations_last_message_at ON conversations(last_message_at);

CREATE TABLE IF NOT EXISTS messages (
  id SERIAL PRIMARY KEY,
  conversation_id INTEGER NOT NULL REFERENCES conversations(id),
  sender_id INTEGER NOT NULL REFERENCES users(id),
  content TEXT NOT NULL,
  created_at TIMESTAMP DEFAULT NOW(),
  read_at TIMESTAMP NULL
);
CREATE INDEX IF NOT EXISTS ix_messages_conversation_id ON messages(conversation_id);
CREATE INDEX IF NOT EXISTS ix_messages_sender_id ON messages(sender_id);
CREATE INDEX IF NOT EXISTS ix_messages_created_at ON messages(created_at);


-- v1.7 product-only chat policy is application-level; no destructive schema change is required.
-- Existing conversations/messages remain valid.

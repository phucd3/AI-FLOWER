-- v1.8 product cards, seller quotes and quote acceptance in direct chat.
ALTER TABLE messages ADD COLUMN IF NOT EXISTS message_type VARCHAR(20) DEFAULT 'TEXT';
ALTER TABLE messages ADD COLUMN IF NOT EXISTS product_id INTEGER NULL REFERENCES products(id);
ALTER TABLE messages ADD COLUMN IF NOT EXISTS variant_id INTEGER NULL REFERENCES product_variants(id);
ALTER TABLE messages ADD COLUMN IF NOT EXISTS quantity INTEGER NULL;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS option_ids JSONB DEFAULT '[]'::jsonb;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS unit_price NUMERIC(12,2) NULL;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS quote_status VARCHAR(20) NULL;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS quote_note TEXT NULL;
ALTER TABLE cart_items ADD COLUMN IF NOT EXISTS custom_unit_price NUMERIC(12,2) NULL;
CREATE INDEX IF NOT EXISTS ix_messages_message_type ON messages(message_type);
CREATE INDEX IF NOT EXISTS ix_messages_product_id ON messages(product_id);
CREATE INDEX IF NOT EXISTS ix_messages_quote_status ON messages(quote_status);

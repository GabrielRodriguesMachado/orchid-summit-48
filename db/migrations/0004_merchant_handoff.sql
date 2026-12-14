ALTER TABLE tickets ADD CONSTRAINT tickets_merchant_handoff CHECK (status = 'closed' OR trigger = 'merchant_request') NOT VALID;

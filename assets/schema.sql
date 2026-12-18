-- Execute in a dedicated database as its owner, never as the HTTP role.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE TABLE IF NOT EXISTS principal (
  digest text PRIMARY KEY,
  tenant text NOT NULL, workspace text NOT NULL,
  actor text NOT NULL, consumer text NOT NULL, role text NOT NULL,
  purposes text[] NOT NULL, enabled boolean NOT NULL DEFAULT true,
  expires timestamptz, UNIQUE(tenant,workspace,actor)
);
CREATE OR REPLACE FUNCTION authenticate(d text)
RETURNS TABLE(tenant text,workspace text,actor text,consumer text,role text,purposes text[])
LANGUAGE sql SECURITY DEFINER STABLE SET search_path = pg_catalog,public AS $$
 SELECT tenant,workspace,actor,consumer,role,purposes FROM public.principal
 WHERE digest=d AND enabled AND (expires IS NULL OR expires>now());
$$;
REVOKE ALL ON FUNCTION authenticate(text) FROM PUBLIC;
CREATE TABLE IF NOT EXISTS entity (
  tenant text NOT NULL DEFAULT current_setting('app.tenant'),
  workspace text NOT NULL DEFAULT current_setting('app.workspace'),
  kind text NOT NULL, id text NOT NULL,
  body jsonb NOT NULL CHECK(jsonb_typeof(body)='object'),
  serial bigint GENERATED ALWAYS AS IDENTITY,
  PRIMARY KEY(tenant,workspace,id)
);
CREATE INDEX IF NOT EXISTS entity_kind ON entity(tenant,workspace,kind,serial DESC);
CREATE INDEX IF NOT EXISTS entity_status ON entity(tenant,workspace,kind,(body->>'status'),serial);
CREATE INDEX IF NOT EXISTS entity_names ON entity USING gin ((body->>'name') gin_trgm_ops) WHERE kind='asset';
CREATE INDEX IF NOT EXISTS entity_target ON entity(tenant,workspace,kind,(body->>'targetId')) WHERE kind='grant';
CREATE INDEX IF NOT EXISTS entity_owner ON entity(tenant,workspace,kind,(body->>'assetId'));
CREATE INDEX IF NOT EXISTS entity_digest ON entity(tenant,workspace,(body->>'sha256')) WHERE kind='media';
CREATE UNIQUE INDEX IF NOT EXISTS revision_number ON entity(tenant,workspace,(body->>'assetId'),(body->>'seq')) WHERE kind='revision';
CREATE UNIQUE INDEX IF NOT EXISTS active_work ON entity(tenant,workspace,(body->>'fingerprint')) WHERE kind='job' AND body->>'status' IN ('queued','running','unknown');
CREATE TABLE IF NOT EXISTS edge (
  tenant text NOT NULL DEFAULT current_setting('app.tenant'),
  workspace text NOT NULL DEFAULT current_setting('app.workspace'),
  src text NOT NULL, dst text NOT NULL, relation text NOT NULL,
  PRIMARY KEY(tenant,workspace,src,dst,relation),
  FOREIGN KEY(tenant,workspace,src) REFERENCES entity,
  FOREIGN KEY(tenant,workspace,dst) REFERENCES entity
);
CREATE INDEX IF NOT EXISTS reverse_link ON edge(tenant,workspace,dst);
CREATE TABLE IF NOT EXISTS outbox (
  tenant text NOT NULL DEFAULT current_setting('app.tenant'),
  workspace text NOT NULL DEFAULT current_setting('app.workspace'),
  seq bigint GENERATED ALWAYS AS IDENTITY,
  actor text NOT NULL, action text NOT NULL, target text NOT NULL,
  recorded timestamptz NOT NULL DEFAULT clock_timestamp(), detail jsonb NOT NULL,
  PRIMARY KEY(tenant,workspace,seq)
);
CREATE TABLE IF NOT EXISTS replay (
  tenant text NOT NULL DEFAULT current_setting('app.tenant'),
  workspace text NOT NULL DEFAULT current_setting('app.workspace'),
  actor text NOT NULL, key text NOT NULL, request_hash text NOT NULL, response jsonb NOT NULL,
  PRIMARY KEY(tenant,workspace,actor,key)
);
DO $$
DECLARE rel text;
BEGIN
  FOREACH rel IN ARRAY ARRAY['principal','entity','edge','outbox','replay'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',rel);
    EXECUTE format('DROP POLICY IF EXISTS by_space ON %I',rel);
    EXECUTE format('CREATE POLICY by_space ON %I USING
      (tenant=current_setting(''app.tenant'',true) AND workspace=current_setting(''app.workspace'',true))',rel);
  END LOOP;
END $$;
CREATE OR REPLACE FUNCTION guard_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.kind NOT IN ('asset','grant','request','budget','job','upload','evaluation','capability')
    OR OLD.kind <> NEW.kind OR OLD.id <> NEW.id THEN
    RAISE EXCEPTION 'immutable record';
 END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER history_guard BEFORE UPDATE ON entity FOR EACH ROW EXECUTE FUNCTION guard_history();
CREATE INDEX IF NOT EXISTS by_draft ON entity(tenant,workspace,(body->>'draftId')) WHERE kind='asset';

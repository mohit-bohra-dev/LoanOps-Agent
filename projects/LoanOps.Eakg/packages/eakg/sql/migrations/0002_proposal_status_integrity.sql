-- M1a: proposals must not claim steward statuses (approved / modified).
-- Those statuses are produced only by folding human decide events
-- (eakg_decisions with event=ontology.decision + action approve|modify).
-- Idempotent: recreate function + trigger.

CREATE OR REPLACE FUNCTION eakg_reject_steward_status_on_proposal()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    st text;
BEGIN
    st := lower(coalesce(NEW.payload->>'status', ''));
    IF st IN ('approved', 'modified') THEN
        RAISE EXCEPTION
            'eakg_proposals integrity: payload.status=% is steward-only; write a decide event instead',
            st
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_eakg_proposals_no_steward_status ON eakg_proposals;

CREATE TRIGGER trg_eakg_proposals_no_steward_status
    BEFORE INSERT OR UPDATE OF payload ON eakg_proposals
    FOR EACH ROW
    EXECUTE PROCEDURE eakg_reject_steward_status_on_proposal();

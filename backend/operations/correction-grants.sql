GRANT USAGE ON SCHEMA evidence TO human_record_intake;
GRANT EXECUTE ON FUNCTION evidence.correction_staffed(),
    evidence.submit_correction(uuid,text,text,boolean) TO human_record_intake;

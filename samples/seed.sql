INSERT INTO handover_head
    (handover_id, batch_no, status, row_version, updated_step)
VALUES
    ('H-OLD-001', 'BATCH-OLD', 'ARCHIVED', 7, 'seed');

INSERT INTO temperature_sample
    (handover_id, probe_no, temperature_c, confirmed, row_version)
VALUES
    ('H-OLD-001', 'P-OLD-1', -20.1, 1, 3);

INSERT INTO probe_link
    (handover_id, box_no, probe_no, row_version)
VALUES
    ('H-OLD-001', 'BOX-OLD', 'P-OLD-1', 2);

INSERT INTO handover_signoff
    (handover_id, signed_by, sign_result, row_version)
VALUES
    ('H-OLD-001', 'legacy-operator', 'ARCHIVED', 1);

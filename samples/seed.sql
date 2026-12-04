-- 闸口内核样例种子数据：拖车档案 + 三个班组的历史预约行
-- 种子行带有各自的 row_version / last_sp，用于验证更新还原与版本回退。

INSERT INTO truck
    (truck_plate, carrier, driver_name, driver_license, cert_doc_no, cert_expiry, axle_count, max_gross_kg, row_version, last_sp)
VALUES
    ('粤A-T1001', '穗通快运', '陈海波', 'DL-4401-0091', 'CERT-A-1001', '2027-06-30', 6, 49000, 1, 'seed'),
    ('粤A-T1002', '穗通快运', '林晓峰', 'DL-4401-0127', 'CERT-A-1002', '2026-11-30', 5, 42000, 1, 'seed'),
    ('粤A-T2001', '穗通快运', '黄志强', 'DL-4401-0203', 'CERT-A-2001', '2028-01-15', 6, 49000, 2, 'seed'),
    ('粤B-T3001', '鹏海运联', '周文斌', 'DL-4403-0552', 'CERT-B-3001', '2027-03-20', 6, 49000, 1, 'seed'),
    ('粤B-T3002', '鹏海运联', '吴建军', 'DL-4403-0618', 'CERT-B-7788', '2025-12-31', 5, 42000, 1, 'seed'),
    ('粤B-T2002', '鹏海运联', '郑立群', 'DL-4403-0441', 'CERT-B-2002', '2027-09-09', 6, 49000, 2, 'seed'),
    ('粤B-T5001', '鹏海运联', '马俊杰', 'DL-4403-0702', 'CERT-B-5001', '2026-08-01', 6, 49000, 1, 'seed'),
    ('粤C-T4001', '珠港集运', '梁永康', 'DL-4404-0336', 'CERT-C-4001', '2028-05-01', 6, 49000, 1, 'seed'),
    ('粤C-T4002', '珠港集运', '何伟东', 'DL-4404-0388', 'CERT-C-4002', '2026-10-15', 5, 42000, 1, 'seed'),
    ('粤C-T2003', '珠港集运', '罗启明', 'DL-4404-0277', 'CERT-C-2003', '2027-07-22', 6, 49000, 2, 'seed');

INSERT INTO appointment
    (appointment_id, team_id, truck_plate, container_no, container_type, gross_weight_kg,
     seal_no, gate_lane, cert_status, appointment_status, yard_block, bay_slot, row_version, last_sp)
VALUES
    ('AP-SEED-2001', 'TEAM_A', '粤A-T2001', 'CSNU-SEED-A1', '40HQ', 27400,
     'SL-A-SEED1', NULL, 'VALID', 'BOOKED', 'BLOCK-A01', 'BAY01', 3, 'seed'),
    ('AP-SEED-2002', 'TEAM_B', '粤B-T2002', 'TGBU-SEED-B2', '40HQ', 29800,
     'SL-B-SEED2', NULL, 'VALID', 'BOOKED', 'BLOCK-B02', 'BAY03', 2, 'seed'),
    ('AP-SEED-2003', 'TEAM_C', '粤C-T2003', 'MSCU-SEED-C3', '20GP', 18900,
     'SL-C-SEED3', NULL, 'VALID', 'BOOKED', 'BLOCK-C01', 'BAY04', 1, 'seed');

INSERT INTO gate_check
    (check_id, appointment_id, team_id, cert_doc_no, cert_result, check_note, row_version, last_sp)
VALUES
    ('GC-SEED-2001', 'AP-SEED-2001', 'TEAM_A', 'CERT-A-2001', 'PASS', '换班前已核验', 1, 'seed');

INSERT INTO yard_move
    (move_id, appointment_id, container_no, yard_block, bay_slot, move_status, row_version, last_sp)
VALUES
    ('YM-SEED-2001', 'AP-SEED-2001', 'CSNU-SEED-A1', 'BLOCK-A01', 'BAY01', 'DONE', 1, 'seed');

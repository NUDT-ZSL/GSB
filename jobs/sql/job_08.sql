SELECT t.tile_id,
       vc.version_id,
       vc.version_no,
       t.x,
       t.y,
       t.geom_x,
       t.geom_y
FROM tiles AS t
JOIN version_cache AS vc
  ON vc.tile_id = t.tile_id
WHERE t.x BETWEEN 33 AND 57
  AND t.y BETWEEN 11 AND 35
  AND vc.version_id = 2
ORDER BY t.tile_id, vc.version_id;

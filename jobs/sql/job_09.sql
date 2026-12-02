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
WHERE t.x BETWEEN 35 AND 54
  AND t.y BETWEEN 5 AND 35
  AND vc.version_id = 6
ORDER BY t.tile_id, vc.version_id;

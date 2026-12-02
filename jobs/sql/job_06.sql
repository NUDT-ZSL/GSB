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
WHERE t.x BETWEEN 24 AND 47
  AND t.y BETWEEN 18 AND 37
  AND vc.version_id = 6
ORDER BY t.tile_id, vc.version_id;

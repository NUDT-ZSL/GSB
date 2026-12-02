"""Small 3D geometry toolkit built only on the Python standard library.

Conventions
----------
* ``Vec3`` is a tuple of three floats.
* ``Triangle`` is a tuple of three ``Vec3`` vertices.
* A plane is ``(normal, offset)`` with equation ``dot(normal, p) = offset``;
  the normal does not have to be unit length (it is normalized internally).
"""

import math

Vec3 = tuple[float, float, float]
Triangle = tuple[Vec3, Vec3, Vec3]
Plane = tuple[Vec3, float]

EPS = 1e-9
MERGE_EPS = 1e-6


def vadd(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vsub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vscale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def vdot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def vcross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def vlen(a: Vec3) -> float:
    return math.sqrt(vdot(a, a))


def vdist(a: Vec3, b: Vec3) -> float:
    return vlen(vsub(a, b))


def vnorm(a: Vec3) -> Vec3:
    length = vlen(a)
    if length < EPS:
        raise ValueError("zero-length vector cannot be normalized")
    return vscale(a, 1.0 / length)


def vlerp(a: Vec3, b: Vec3, t: float) -> Vec3:
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def normalize_plane(plane: Plane) -> Plane:
    normal, offset = plane
    unit = vnorm(normal)
    return unit, offset / vlen(normal)


def plane_signed_distance(point: Vec3, plane: Plane) -> float:
    normal, offset = normalize_plane(plane)
    return vdot(normal, point) - offset


def bbox_corners(bbox: tuple[Vec3, Vec3]) -> list[Vec3]:
    lo, hi = bbox
    return [
        (lo[0], lo[1], lo[2]),
        (hi[0], lo[1], lo[2]),
        (lo[0], hi[1], lo[2]),
        (hi[0], hi[1], lo[2]),
        (lo[0], lo[1], hi[2]),
        (hi[0], lo[1], hi[2]),
        (lo[0], hi[1], hi[2]),
        (hi[0], hi[1], hi[2]),
    ]


def bbox_dot_range(bbox: tuple[Vec3, Vec3], normal: Vec3) -> tuple[float, float]:
    """Return (min, max) of dot(normal, corner) over the AABB."""
    values = [vdot(corner, normal) for corner in bbox_corners(bbox)]
    return min(values), max(values)


def bbox_contains_point(bbox: tuple[Vec3, Vec3], point: Vec3, tol: float = EPS) -> bool:
    lo, hi = bbox
    return all(lo[i] - tol <= point[i] <= hi[i] + tol for i in range(3))


def ray_triangle(origin: Vec3, direction: Vec3, tri: Triangle) -> float | None:
    """Möller–Trumbore ray/triangle intersection.

    Returns the positive distance ``t`` along the (unit or unnormalized) ray,
    or ``None`` when there is no intersection in front of the origin.
    """
    edge1 = vsub(tri[1], tri[0])
    edge2 = vsub(tri[2], tri[0])
    pvec = vcross(direction, edge2)
    det = vdot(edge1, pvec)
    if abs(det) < 1e-12:
        return None
    inv_det = 1.0 / det
    tvec = vsub(origin, tri[0])
    u = vdot(tvec, pvec) * inv_det
    if u < -1e-9 or u > 1.0 + 1e-9:
        return None
    qvec = vcross(tvec, edge1)
    v = vdot(direction, qvec) * inv_det
    if v < -1e-9 or u + v > 1.0 + 1e-9:
        return None
    t = vdot(edge2, qvec) * inv_det
    if t > EPS:
        return t
    return None


def ray_mesh_nearest(
    origin: Vec3, direction: Vec3, mesh: list[Triangle]
) -> float | None:
    """Nearest positive ray hit distance against a triangle mesh."""
    nearest = None
    for tri in mesh:
        hit = ray_triangle(origin, direction, tri)
        if hit is not None and (nearest is None or hit < nearest):
            nearest = hit
    return nearest


def segment_hits_mesh(
    start: Vec3, end: Vec3, mesh: list[Triangle], tol: float = 1e-7
) -> bool:
    """Whether the open segment ``start->end`` passes through the mesh.

    A hit at (or extremely close to) the start point is ignored so that rays
    sampled exactly on a surface do not count the surface they originate on.
    """
    delta = vsub(end, start)
    length = vlen(delta)
    if length <= EPS:
        return False
    direction = vscale(delta, 1.0 / length)
    for tri in mesh:
        hit = ray_triangle(start, direction, tri)
        if hit is None:
            continue
        if hit > tol and hit < length - tol:
            return True
    return False


def point_inside_mesh(point: Vec3, mesh: list[Triangle]) -> bool:
    """Parity ray-cast point-in-solid test along the +X axis.

    Hits at (nearly) the same distance are clustered so a ray crossing a
    shared triangle edge/vertex is counted once instead of once per adjacent
    triangle.
    """
    direction = (1.0, 0.0, 0.0)
    hit_distances: list[float] = []
    for tri in mesh:
        hit = ray_triangle(point, direction, tri)
        if hit is not None and hit > 1e-8:
            hit_distances.append(hit)
    hit_distances.sort()
    clusters = 0
    last_distance: float | None = None
    for distance in hit_distances:
        if last_distance is None or distance - last_distance > 1e-7:
            clusters += 1
            last_distance = distance
    return clusters % 2 == 1


def _edge_plane_intersection(
    a: Vec3, b: Vec3, da: float, db: float, offset: float
) -> Vec3 | None:
    """Intersection of segment a-b with plane dot(n,p)=offset via distances."""
    if abs(da) <= MERGE_EPS and abs(db) <= MERGE_EPS:
        return None
    if (da > MERGE_EPS and db > MERGE_EPS) or (
        da < -MERGE_EPS and db < -MERGE_EPS
    ):
        return None
    denom = da - db
    if abs(denom) < EPS:
        return None
    t = da / (da - db)
    return vlerp(a, b, t)


def plane_triangle_intersection(
    tri: Triangle, plane: Plane
) -> tuple[list[Vec3], bool]:
    """Intersect one triangle with a plane.

    Returns ``(points, coplanar)``. For a crossing triangle ``points`` holds
    the two segment endpoints; for a coplanar triangle it holds its three
    vertices (the caller treats it as a standalone polygon).
    """
    normal, offset = normalize_plane(plane)
    dists = [vdot(v, normal) - offset for v in tri]
    if all(abs(d) <= MERGE_EPS for d in dists):
        return [tri[0], tri[1], tri[2]], True
    points: list[Vec3] = []
    edges = ((0, 1), (1, 2), (2, 0))
    for i, j in edges:
        point = _edge_plane_intersection(
            tri[i], tri[j], dists[i], dists[j], offset
        )
        if point is not None:
            points.append(point)
    unique: list[Vec3] = []
    for point in points:
        if not any(vdist(point, other) < MERGE_EPS for other in unique):
            unique.append(point)
    return unique, False


def point_key(point: Vec3, precision: int = 6) -> tuple[float, float, float]:
    return (
        round(point[0], precision),
        round(point[1], precision),
        round(point[2], precision),
    )


def stitch_segments(segments: list[tuple[Vec3, Vec3]]) -> list[list[Vec3]]:
    """Stitch plane/triangle segments into closed polygonal loops."""
    if not segments:
        return []
    adjacency: dict[tuple, list[int]] = {}
    endpoint_keys: list[tuple[tuple, tuple]] = []
    for index, (a, b) in enumerate(segments):
        ka, kb = point_key(a), point_key(b)
        endpoint_keys.append((ka, kb))
        adjacency.setdefault(ka, []).append(index)
        adjacency.setdefault(kb, []).append(index)

    used: set[int] = set()
    loops: list[list[Vec3]] = []
    for start_index in range(len(segments)):
        if start_index in used:
            continue
        ka, kb = endpoint_keys[start_index]
        used.add(start_index)
        # Both endpoints of the seed segment belong to the loop; the walk
        # continues from the second endpoint and closes back at the first.
        start_key = ka
        loop_keys = [ka, kb]
        current_key = kb
        closed = False
        for _step in range(len(segments) + 2):
            candidates = [
                idx
                for idx in adjacency.get(current_key, [])
                if idx not in used
            ]
            if not candidates:
                break
            next_index = candidates[0]
            used.add(next_index)
            eka, ekb = endpoint_keys[next_index]
            next_key = ekb if eka == current_key else eka
            current_key = next_key
            if current_key == start_key:
                closed = True
                break
            loop_keys.append(next_key)
        loop_points = [
            (float(k[0]), float(k[1]), float(k[2])) for k in loop_keys
        ]
        if closed and len(loop_points) >= 3:
            loops.append(loop_points)
        elif len(loop_points) >= 3:
            loops.append(loop_points)
    return loops


def polygon_area_3d(poly: list[Vec3]) -> float:
    """Unsigned area of a planar polygon via the cross-product shoelace."""
    if len(poly) < 3:
        return 0.0
    accum = (0.0, 0.0, 0.0)
    for i in range(len(poly)):
        accum = vadd(accum, vcross(poly[i], poly[(i + 1) % len(poly)]))
    return 0.5 * vlen(accum)


def plane_basis(plane: Plane) -> tuple[Vec3, Vec3]:
    """Return two orthonormal in-plane basis vectors."""
    normal, _ = normalize_plane(plane)
    reference = (0.0, 0.0, 1.0)
    if abs(vdot(normal, reference)) > 0.9:
        reference = (0.0, 1.0, 0.0)
    u = vnorm(vcross(reference, normal))
    v = vcross(normal, u)
    return u, v


def project_to_plane_2d(point: Vec3, plane: Plane, origin: Vec3, u: Vec3, v: Vec3) -> tuple[float, float]:
    relative = vsub(point, origin)
    return vdot(relative, u), vdot(relative, v)


def point_in_polygon_2d(point: tuple[float, float], poly: list[tuple[float, float]]) -> bool:
    x, y = point
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        intersects = ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) or EPS) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def sample_rect_face(
    bbox: tuple[Vec3, Vec3], axis: int, side: int, step: float
) -> list[Vec3]:
    """Fixed-density cell-center grid on one AABB face.

    ``axis`` is the fixed coordinate axis (0=x,1=y,2=z); ``side`` is +1
    for the upper coordinate face and -1 for the lower face.
    """
    lo, hi = bbox
    fixed = hi[axis] if side > 0 else lo[axis]
    axes = [i for i in range(3) if i != axis]
    a0, a1 = axes
    points: list[Vec3] = []
    start_a = lo[a0] + step * 0.5
    start_b = lo[a1] + step * 0.5
    count_a = max(1, int(math.floor((hi[a0] - lo[a0]) / step + 1e-9)))
    count_b = max(1, int(math.floor((hi[a1] - lo[a1]) / step + 1e-9)))
    for ia in range(count_a):
        ca = start_a + ia * step
        if ca > hi[a0] - 1e-9:
            continue
        for ib in range(count_b):
            cb = start_b + ib * step
            if cb > hi[a1] - 1e-9:
                continue
            point = [0.0, 0.0, 0.0]
            point[axis] = fixed
            point[a0] = ca
            point[a1] = cb
            points.append((point[0], point[1], point[2]))
    return points


def sample_polygon_in_plane(
    poly: list[Vec3], plane: Plane, step: float
) -> list[Vec3]:
    """Cell-center grid samples inside a planar polygon at fixed density."""
    if len(poly) < 3 or step <= 0:
        return []
    u, v = plane_basis(plane)
    origin = poly[0]
    coords_2d = [project_to_plane_2d(p, plane, origin, u, v) for p in poly]
    xs = [c[0] for c in coords_2d]
    ys = [c[1] for c in coords_2d]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    points: list[Vec3] = []
    count_x = max(1, int(math.floor((max_x - min_x) / step + 1e-9)))
    count_y = max(1, int(math.floor((max_y - min_y) / step + 1e-9)))
    for ix in range(count_x):
        cx = min_x + step * 0.5 + ix * step
        if cx > max_x - 1e-9:
            continue
        for iy in range(count_y):
            cy = min_y + step * 0.5 + iy * step
            if cy > max_y - 1e-9:
                continue
            if point_in_polygon_2d((cx, cy), coords_2d):
                point_3d = vadd(origin, vadd(vscale(u, cx), vscale(v, cy)))
                points.append(point_3d)
    return points


def make_box_mesh(lo: Vec3, hi: Vec3) -> list[Triangle]:
    """Triangulated closed axis-aligned box (12 triangles)."""
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    p = {
        "000": (x0, y0, z0),
        "100": (x1, y0, z0),
        "010": (x0, y1, z0),
        "110": (x1, y1, z0),
        "001": (x0, y0, z1),
        "101": (x1, y0, z1),
        "011": (x0, y1, z1),
        "111": (x1, y1, z1),
    }
    return [
        (p["000"], p["110"], p["100"]),
        (p["000"], p["010"], p["110"]),
        (p["001"], p["101"], p["111"]),
        (p["001"], p["111"], p["011"]),
        (p["000"], p["100"], p["101"]),
        (p["000"], p["101"], p["001"]),
        (p["010"], p["011"], p["111"]),
        (p["010"], p["111"], p["110"]),
        (p["000"], p["001"], p["011"]),
        (p["000"], p["011"], p["010"]),
        (p["100"], p["110"], p["111"]),
        (p["100"], p["111"], p["101"]),
    ]


def make_sphere_mesh(
    center: Vec3, radius: float, segments: int = 10, rings: int = 7
) -> list[Triangle]:
    """Low-poly UV sphere; vertices are shared geometrically per grid node."""
    cx, cy, cz = center
    grid: list[list[Vec3]] = []
    for i in range(rings + 1):
        phi = math.pi * i / rings
        row: list[Vec3] = []
        for j in range(segments):
            theta = 2.0 * math.pi * j / segments
            row.append(
                (
                    cx + radius * math.sin(phi) * math.cos(theta),
                    cy + radius * math.cos(phi),
                    cz + radius * math.sin(phi) * math.sin(theta),
                )
            )
        grid.append(row)
    triangles: list[Triangle] = []
    for i in range(rings):
        for j in range(segments):
            jn = (j + 1) % segments
            a = grid[i][j]
            b = grid[i + 1][j]
            c = grid[i + 1][jn]
            d = grid[i][jn]
            triangles.append((a, b, c))
            triangles.append((a, c, d))
    return triangles


def mesh_bbox(mesh: list[Triangle]) -> tuple[Vec3, Vec3]:
    xs = [v[0] for tri in mesh for v in tri]
    ys = [v[1] for tri in mesh for v in tri]
    zs = [v[2] for tri in mesh for v in tri]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def make_ellipsoid_mesh(
    center: Vec3,
    radii: Vec3,
    segments: int = 12,
    rings: int = 8,
) -> list[Triangle]:
    """Low-poly closed ellipsoid triangulation."""
    cx, cy, cz = center
    rx, ry, rz = radii
    grid: list[list[Vec3]] = []
    for i in range(rings + 1):
        phi = math.pi * i / rings
        row: list[Vec3] = []
        for j in range(segments):
            theta = 2.0 * math.pi * j / segments
            row.append(
                (
                    cx + rx * math.sin(phi) * math.cos(theta),
                    cy + ry * math.cos(phi),
                    cz + rz * math.sin(phi) * math.sin(theta),
                )
            )
        grid.append(row)
    triangles: list[Triangle] = []
    for i in range(rings):
        for j in range(segments):
            jn = (j + 1) % segments
            a = grid[i][j]
            b = grid[i + 1][j]
            c = grid[i + 1][jn]
            d = grid[i][jn]
            triangles.append((a, b, c))
            triangles.append((a, c, d))
    return triangles

"""Shaded axonometric views of the delivered OSM and of the source IFC, in the same projection (model report).

Painter's algorithm on polygons (OSM surfaces) or triangles (IFC meshes); light from a fixed direction. Pure PIL,
no GPU. The view azimuth is measured in the model frame (0 = looking from -y towards +y, 90 = from +x)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

OSM_COLORS = {"Wall": (226, 221, 211), "RoofCeiling": (172, 92, 76), "Floor": (150, 150, 150),
              "Ground": (140, 105, 70), "Window": (70, 130, 220), "Door": (230, 140, 40),
              "GlassDoor": (120, 175, 235), "tree": (90, 150, 80), "shade": (115, 115, 115)}
IFC_COLORS = {"IfcWall": (220, 214, 204), "IfcSlab": (190, 190, 190), "IfcRoof": (150, 95, 80),
              "IfcWindow": (110, 160, 215), "IfcDoor": (140, 100, 60), "IfcCurtainWall": (140, 190, 230),
              "IfcPlate": (140, 190, 230), "IfcColumn": (180, 180, 180), "IfcRailing": (80, 80, 80),
              "IfcSite": (140, 180, 115), "IfcGeographicElement": (110, 160, 95),
              "IfcBuildingElementProxy": (150, 175, 125)}
LIGHT = np.array([0.35, -0.55, 0.75]) / np.linalg.norm([0.35, -0.55, 0.75])


def osm_polygons(osm, hosts: bool = False) -> list[tuple]:
    """World polygons of what is seen from outside: exterior and ground surfaces, subsurfaces, shading.

    ``(points, colour)`` each; with ``hosts`` a third item: for a subsurface the index of its host surface in the
    list, else None (``draw`` paints each opening right after its own wall)."""
    out = []

    def world(s, tr):
        return np.array([[p.x(), p.y(), p.z()] for p in (tr * s.vertices())])

    for sp in osm.getSpaces():
        tr = sp.transformation()
        for f in sp.surfaces():
            bc = f.outsideBoundaryCondition()
            if bc in ("Surface", "Adiabatic"):
                continue
            host = len(out)
            out.append((world(f, tr), OSM_COLORS["Ground" if bc == "Ground" else f.surfaceType()], None))
            pts = world(f, tr)
            n = _newell(pts)  # outward for any ring (counter-clockwise seen from outside)
            n = n / (np.linalg.norm(n) or 1.0)
            for sub in f.subSurfaces():
                t = sub.subSurfaceType()
                col = OSM_COLORS["GlassDoor"] if t == "GlassDoor" else OSM_COLORS["Door"] if "Door" in t \
                    else OSM_COLORS["Window"]
                # 3 cm in front of its wall: drawn after it (painter's order), never hidden by its own wall
                out.append((world(sub, tr) + 0.03 * n, col, host))
    for g in osm.getShadingSurfaceGroups():
        tr = g.transformation()
        for s in g.shadingSurfaces():
            out.append((world(s, tr), OSM_COLORS["tree" if "tree" in s.nameString().lower() else "shade"], None))
    return out if hosts else [(p, c) for p, c, _ in out]


def ifc_triangles(paths: list[Path], classes: list[str] | None = None) -> tuple[np.ndarray, np.ndarray, int]:
    """(triangles n x 3 x 3, colours n x 3, triangles of the first file): meshes of the IFC elements."""
    import ifcopenshell

    from bim2osm.ifcplan import _meshes

    tris, cols, first = [], [], 0
    for i, p in enumerate(paths):
        f = ifcopenshell.open(str(p))
        els = [e for c in (classes or list(IFC_COLORS)) for e in f.by_type(c) if e.Representation is not None]
        m = _meshes(f, els, 8)
        for e in els:
            if e.id() in m:
                v, fa = m[e.id()]
                tris.append(v[fa])
                cols.append(np.repeat([IFC_COLORS.get(e.is_a(), (170, 170, 170))], len(fa), axis=0))
        if i == 0:
            first = sum(len(t) for t in tris)
    return np.concatenate(tris), np.concatenate(cols), first


def _newell(p: np.ndarray) -> np.ndarray:
    q = np.roll(p, -1, axis=0)
    return np.array([((p[:, 1] - q[:, 1]) * (p[:, 2] + q[:, 2])).sum(), ((p[:, 2] - q[:, 2]) * (p[:, 0] + q[:, 0])).sum(),
                     ((p[:, 0] - q[:, 0]) * (p[:, 1] + q[:, 1])).sum()])


def draw(polys: list[tuple], azimuth: float, size=(1400, 1000), centre=None, span=None,
         elevation: float = 28.0, outline: bool = True, clip: float | None = None, keep_back: set | None = None,
         line: int = 1):
    """PIL image of the polygons seen from ``azimuth`` (degrees) at ``elevation``.

    A polygon may carry a third item, the index of its host polygon (``osm_polygons(osm, hosts=True)``): it is then
    painted right after its host, so an opening covers its own wall and is covered by whatever covers the wall."""
    from PIL import Image, ImageDraw

    pts = np.vstack([t[0] for t in polys])
    c0 = pts.mean(axis=0) if centre is None else centre
    a, el = math.radians(azimuth), math.radians(elevation)
    R = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    proj, depth = [], {}  # depth: input index -> painter's depth of the drawn polygon
    to_eye = np.array([0.0, -math.cos(el), math.sin(el)])  # towards the camera, in the rotated frame
    for i, (p, col, *rest) in enumerate(polys):
        if keep_back is not None and col not in keep_back and len(p) >= 3 and (R @ _newell(p)) @ to_eye < 0:
            continue  # a face turned away (the far side of the building) would be painted over the near windows
        q = (p - c0) @ R.T
        if clip and (np.abs(q[:, 0]).max() > clip or np.abs(q[:, 1]).max() > clip or np.abs(q[:, 2]).max() > clip / 2):
            continue
        x, y = q[:, 0], q[:, 1] * math.sin(el) + q[:, 2] * math.cos(el)
        d = q[:, 1] * math.cos(el) - q[:, 2] * math.sin(el)
        if len(p) >= 3:
            n = np.cross(p[1] - p[0], p[2] - p[0])
            shade = 0.6 + 0.4 * abs(float(n @ LIGHT)) / (np.linalg.norm(n) + 1e-12)
        else:
            shade = 1.0
        depth[i] = float(d.mean())
        proj.append((rest[0] if rest else None, i, x, y, tuple(int(min(255, c * shade)) for c in col)))
    if not proj:
        return Image.new("RGB", size, "white")
    # an opening is painted right after its wall (painter's order fails for a long wall, whose centre can be nearer
    # than a window at its far end, but a global "on top" painted the windows of a hidden courtyard wall over the roof
    # in front of it). Only walls and other root polygons are sorted; each is followed
    # by its openings, so whatever comes next covers both. An opening whose wall was not drawn (a back face, clipped)
    # is not drawn either. Back faces were dropped above (2026-11-20).
    kids: dict[int, list] = {}
    for h, i, x, y, col in proj:
        if h is not None:
            kids.setdefault(h, []).append((depth[i], x, y, col))
    roots = sorted(((depth[i], i, x, y, col) for h, i, x, y, col in proj if h is None), key=lambda t: -t[0])
    proj = [g for d, i, x, y, col in roots for g in [(d, x, y, col), *kids.get(i, [])]]
    if not proj:
        return Image.new("RGB", size, "white")
    xs = np.concatenate([x for _, x, _, _ in proj])
    ys = np.concatenate([y for _, _, y, _ in proj])
    w, h = size
    sc = 0.92 * min(w / max(np.ptp(xs), 1e-6), h / max(np.ptp(ys), 1e-6)) if span is None else w / span
    cx, cy = (xs.max() + xs.min()) / 2, (ys.max() + ys.min()) / 2
    img = Image.new("RGB", size, "white")
    dr = ImageDraw.Draw(img)
    for _, x, y, col in proj:  # already in painter's order
        dr.polygon([(w / 2 + (a_ - cx) * sc, h / 2 - (b_ - cy) * sc) for a_, b_ in zip(x, y)], fill=col,
                   outline=(70, 70, 70) if outline else None, width=line)
    return img


def osm_views(osm, out: Path, azimuths=(30, 120, 210, 300), size=(900, 650)) -> Path:
    """2 x 2 composite of the OSM from four corners."""
    from PIL import Image

    polys = osm_polygons(osm, hosts=True)
    ss = 3  # drawn three times larger and filtered down: sharp, antialiased edges
    tiles = [draw(polys, az, (size[0] * ss, size[1] * ss), keep_back={OSM_COLORS["shade"], OSM_COLORS["tree"]},
                  line=ss).resize(size, Image.LANCZOS) for az in azimuths]
    img = Image.new("RGB", (size[0] * 2, size[1] * 2), "white")
    for i, t in enumerate(tiles):
        img.paste(t, ((i % 2) * size[0], (i // 2) * size[1]))
    img.save(out)
    return out


def ifc_view(paths: list[Path], out: Path, azimuth: float = 210, size=(1400, 1000), radius: float = 40.0,
             cache: Path | None = None) -> Path:
    """The source IFC (building first, then site/terrain files) from one corner, cropped to ``radius`` m around
    the building; triangles cached in ``cache`` (.npz) because meshing takes a minute."""
    if cache and cache.exists():
        z = np.load(cache)
        P, C, nb = z["P"], z["C"], int(z["nb"])
    else:
        P, C, nb = ifc_triangles(paths)
        if cache:
            cache.parent.mkdir(parents=True, exist_ok=True)
            np.savez(cache, P=P, C=C, nb=nb)
    centre = P[:nb].reshape(-1, 3).mean(axis=0)
    # a depth buffer, not the painter's order: large terrain triangles sorted by their centres drew over the building
    # and each other, and a triangle with one corner past the radius was dropped whole
    raster(P, np.asarray(C, float), azimuth, size, centre=centre, clip=radius).save(out)
    return out


def raster(P, C, azimuth, size=(1400, 1000), centre=None, elevation=28.0, clip=None, ss=3, edges=True):
    """Triangles P (n x 3 x 3) with colours C (n x 3) seen from ``azimuth``: a depth buffer at ``ss`` times the size,
    feature edges darkened, then filtered down (sharp, antialiased). ``clip``: metres of ground kept around the
    centre, cut per pixel (a large terrain triangle is cut cleanly, not dropped)."""
    from PIL import Image

    P = np.asarray(P, float)
    c0 = P.reshape(-1, 3).mean(axis=0) if centre is None else np.asarray(centre, float)
    a, el = math.radians(azimuth), math.radians(elevation)
    R = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    q = (P - c0) @ R.T
    sx = q[..., 0]
    sy = q[..., 1] * math.sin(el) + q[..., 2] * math.cos(el)
    dep = q[..., 1] * math.cos(el) - q[..., 2] * math.sin(el)
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    nl = np.linalg.norm(n, axis=1)
    keep = nl > 1e-12
    if clip:  # frame from what lies in the clip
        inside = (np.hypot(q[..., 0], q[..., 1]).max(axis=1) <= clip) & (np.abs(q[..., 2]).max(axis=1) <= clip / 2)
        keep &= np.hypot(q[..., 0], q[..., 1]).min(axis=1) <= clip
    else:
        inside = keep
    nn = np.zeros_like(n)
    nn[keep] = n[keep] / nl[keep, None]
    shade = 0.6 + 0.4 * np.abs(nn @ LIGHT)
    W, H = size[0] * ss, size[1] * ss
    fx, fy = sx[inside & keep], sy[inside & keep]
    sc = 0.92 * min(W / max(np.ptp(fx), 1e-6), H / max(np.ptp(fy), 1e-6))
    cx, cy = (fx.max() + fx.min()) / 2, (fy.max() + fy.min()) / 2
    px = W / 2 + (sx - cx) * sc
    py = H / 2 - (sy - cy) * sc
    zbuf = np.full(W * H, np.inf)
    ibuf = np.full(W * H, -1, np.int64)

    def put(pix, d, tri):
        if not len(pix):
            return
        o = np.lexsort((d, pix))
        pix, d, tri = pix[o], d[o], tri[o]
        first = np.r_[True, pix[1:] != pix[:-1]]
        pix, d, tri = pix[first], d[first], tri[first]
        better = d < zbuf[pix]
        zbuf[pix[better]] = d[better]
        ibuf[pix[better]] = tri[better]

    # planes over the screen: depth and ground position are affine in (x, y) for a parallel projection
    def plane(v):
        ax, ay, bx, by, cx_, cy_ = px[:, 0], py[:, 0], px[:, 1], py[:, 1], px[:, 2], py[:, 2]
        det = (bx - ax) * (cy_ - ay) - (cx_ - ax) * (by - ay)
        det = np.where(np.abs(det) > 1e-12, det, np.inf)
        ga = ((v[:, 1] - v[:, 0]) * (cy_ - ay) - (v[:, 2] - v[:, 0]) * (by - ay)) / det
        gb = ((v[:, 2] - v[:, 0]) * (bx - ax) - (v[:, 1] - v[:, 0]) * (cx_ - ax)) / det
        return ga, gb, v[:, 0] - ga * ax - gb * ay

    pd = plane(dep)
    pg = (plane(q[..., 0]), plane(q[..., 1])) if clip else None
    y0 = np.clip(np.ceil(py.min(axis=1) - 0.5), 0, H).astype(np.int64)
    y1 = np.clip(np.floor(py.max(axis=1) - 0.5) + 1, 0, H).astype(np.int64)
    rows = np.where(keep, np.maximum(y1 - y0, 0), 0)
    hit = np.zeros(len(P), bool)
    order = np.nonzero(rows)[0]
    cum = np.cumsum(rows[order])
    start = 0
    while start < len(order):  # chunks of about two million scanlines
        end = int(np.searchsorted(cum, (cum[start - 1] if start else 0) + 2_000_000, side="right"))
        end = max(end, start + 1)
        t = order[start:end]
        start = end
        tr = np.repeat(t, rows[t])
        yy = (np.arange(len(tr)) - np.repeat(np.cumsum(rows[t]) - rows[t], rows[t]) + y0[tr]).astype(np.int64)
        yc = yy + 0.5
        lo, hi = np.full(len(tr), np.inf), np.full(len(tr), -np.inf)
        for i, j in ((0, 1), (1, 2), (2, 0)):  # where the scanline crosses each edge
            ya, yb, xa, xb = py[tr, i], py[tr, j], px[tr, i], px[tr, j]
            on = (np.minimum(ya, yb) <= yc) & (yc <= np.maximum(ya, yb)) & (ya != yb)
            x = xa + (yc - ya) * (xb - xa) / np.where(ya != yb, yb - ya, 1)
            lo = np.where(on, np.minimum(lo, x), lo)
            hi = np.where(on, np.maximum(hi, x), hi)
        xl = np.clip(np.ceil(lo - 0.5), 0, W).astype(np.int64)
        xr = np.clip(np.floor(hi - 0.5) + 1, 0, W).astype(np.int64)
        n_ = np.where(np.isfinite(lo), np.maximum(xr - xl, 0), 0)
        hit[np.unique(tr[n_ > 0])] = True
        sel = np.nonzero(n_)[0]
        csum = np.cumsum(n_[sel])
        s0 = 0
        while s0 < len(sel):  # fragments in pieces of about eight million
            s1 = max(int(np.searchsorted(csum, (csum[s0 - 1] if s0 else 0) + 8_000_000, side="right")), s0 + 1)
            k = sel[s0:s1]
            s0 = s1
            ft = np.repeat(tr[k], n_[k])
            fy = np.repeat(yy[k], n_[k])
            fx = np.arange(len(ft)) - np.repeat(np.cumsum(n_[k]) - n_[k], n_[k]) + np.repeat(xl[k], n_[k])
            X, Y = fx + 0.5, fy + 0.5
            d = pd[0][ft] * X + pd[1][ft] * Y + pd[2][ft]
            if clip:
                gx = pg[0][0][ft] * X + pg[0][1][ft] * Y + pg[0][2][ft]
                gy = pg[1][0][ft] * X + pg[1][1][ft] * Y + pg[1][2][ft]
                m = np.hypot(gx, gy) <= clip
                ft, fx, fy, d = ft[m], fx[m], fy[m], d[m]
            put(fy * W + fx, d, ft)
    # a triangle thinner than a pixel (a mullion, a railing bar) still shows: its centre pixel
    thin = np.nonzero(keep & ~hit)[0]
    if len(thin):
        mx, my = px[thin].mean(axis=1), py[thin].mean(axis=1)
        ok = (mx >= 0) & (mx < W) & (my >= 0) & (my < H)
        if clip:
            ok &= np.hypot(q[thin, :, 0].mean(axis=1), q[thin, :, 1].mean(axis=1)) <= clip
        thin, mx, my = thin[ok], mx[ok], my[ok]
        put(my.astype(np.int64) * W + mx.astype(np.int64), dep[thin].mean(axis=1), thin)
    img = np.full((W * H, 3), 255.0)
    on = ibuf >= 0
    img[on] = np.minimum(255, C[ibuf[on]] * shade[ibuf[on], None])
    img = img.reshape(H, W, 3)
    if edges:  # silhouettes (depth jumps) and creases (normals apart) between neighbouring pixels
        ib = ibuf.reshape(H, W)
        zb = np.where(np.isfinite(zbuf), zbuf, 1e9).reshape(H, W)
        nb = np.where(on[:, None], nn[np.maximum(ibuf, 0)], 0).reshape(H, W, 3)
        e = np.zeros((H, W), bool)
        lim = max(0.25, 3 / sc)  # metres
        for dy_, dx_ in ((0, 1), (1, 0)):
            A_ = (slice(0, H - dy_), slice(0, W - dx_))
            B_ = (slice(dy_, H), slice(dx_, W))
            diff = (ib[A_] != ib[B_]) & ((np.abs(zb[A_] - zb[B_]) > lim) | (np.abs((nb[A_] * nb[B_]).sum(-1)) < 0.9))
            e[A_] |= diff
            e[B_] |= diff
        img[e] *= 0.45
    out = Image.fromarray(img.astype(np.uint8))
    return out.resize(size, Image.LANCZOS)

"""Small deterministic orthographic renderer. +Y is up, +Z is the front."""

import json
import math
import struct

import numpy as np
from PIL import Image

from .common import digest


def color(s):
    return tuple(bytes.fromhex(s.lstrip("#")))


def unit(v):
    return v / np.linalg.norm(v, axis=-1, keepdims=True).clip(min=1e-12)


class Mesh:
    """Convex primitives share one triangle buffer for stills, animation and GLB."""

    def __init__(self):
        self.faces = []
        self.paint = []
        self.anchors = {}

    def mark(self, name, point):
        self.anchors[name] = [round(float(v), 5) for v in point]

    def _add(self, verts, faces, center, paint):
        triangles = np.asarray(verts, float)[faces]
        directions = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        keep = np.linalg.norm(directions, axis=1) > 1e-9
        flipped = np.sum(directions * (triangles[:, 0] - center), axis=1) < 0
        triangles[flipped] = triangles[flipped, ::-1]
        self.faces.append(triangles[keep])
        self.paint.extend([color(paint)] * int(keep.sum()))

    def box(self, center, size, paint, tilt=0):
        w, h, d = np.array(size) / 2
        v = np.array([[x, y, z] for x in [-w, w] for y in [-h, h] for z in [-d, d]])
        if tilt:
            c, s = math.cos(tilt), math.sin(tilt)
            v = v @ np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]])
        faces = [
            [0, 1, 3],
            [0, 3, 2],
            [4, 5, 7],
            [4, 7, 6],
            [0, 4, 5],
            [0, 5, 1],
            [2, 6, 7],
            [2, 7, 3],
            [0, 2, 6],
            [0, 6, 4],
            [1, 3, 7],
            [1, 7, 5],
        ]
        self._add(v + center, faces, center, paint)

    def _rings(self, rows, center, paint):
        n = rows.shape[1]
        i = np.arange(n * (len(rows) - 1))
        j = i + 1 - (i % n == n - 1) * n
        surface = np.vstack((np.stack([i, j, j + n], axis=1), np.stack([i, i + n, j + n], axis=1)))
        k = np.arange(1, n - 1)
        cap = np.stack([k * 0, k, k + 1], axis=1)
        self._add(
            rows.reshape(-1, 3), np.vstack((surface, cap, cap + n * (len(rows) - 1))), center, paint
        )

    def tube(self, a, b, r, paint, r2=None, n=10):
        a, b = map(np.array, (a, b))
        axis = unit(b - a)
        first = unit(np.cross(axis, [1, 0, 0] if abs(axis[0]) < 0.8 else [0, 0, 1]))
        second = np.cross(axis, first)
        t = np.arange(n)[:, None] * math.tau / n
        ring = np.cos(t) * first + np.sin(t) * second
        self._rings(
            np.array([a + ring * r, b + ring * (r if r2 is None else r2)]), (a + b) / 2, paint
        )

    def sphere(self, c, size, paint, n=10):
        lat = np.linspace(-math.pi / 2, math.pi / 2, n // 2 + 1)[:, None]
        lon = np.arange(n) * math.tau / n
        points = np.stack(
            (np.cos(lat) * np.sin(lon), np.sin(lat) + lon * 0, np.cos(lat) * np.cos(lon)), axis=-1
        )
        self._rings(points * size + c, c, paint)

    def build(self):
        xyz = np.concatenate(self.faces).astype(np.float32)
        normals = unit(np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]))
        return Geometry(xyz, normals, np.array(self.paint, np.float32), self.anchors)


def frame(yaw, elevation):
    a, b = np.deg2rad([yaw, elevation])
    x, z = np.sin(a), np.cos(a)
    return np.array(
        [
            [z, 0, -x],
            [-x * np.sin(b), np.cos(b), -z * np.sin(b)],
            [x * np.cos(b), np.sin(b), z * np.cos(b)],
        ],
        np.float32,
    )


def raster(triangles, normals, width, height):
    """Depth tested rasterization with barycentric interpolation and back-face culling."""
    depth = np.full((height, width), -np.inf, np.float32)
    ids = np.full((height, width), -1, np.int32)
    low = np.maximum(0, np.ceil(triangles[:, :, :2].min(axis=1)).astype(int))
    high = np.minimum([width, height], np.floor(triangles[:, :, :2].max(axis=1)).astype(int) + 1)
    visible = np.nonzero((normals[:, 2] > 1e-5) & np.all(high > low, axis=1))[0]
    grid = np.arange(max(height, width), dtype=np.float32)
    for index in visible:
        x0, y0 = low[index]
        x1, y1 = high[index]
        a, b, c = triangles[index]
        bx, by, bz = b - a
        cx, cy, cz = c - a
        area = bx * cy - cx * by
        if abs(area) < 1e-7:
            continue
        x = grid[x0:x1] - a[0]
        y = grid[y0:y1, None] - a[1]
        u = (x * cy - y * cx) / area
        v = (y * bx - x * by) / area
        z = a[2] + bz * u + cz * v
        tile = depth[y0:y1, x0:x1]
        hit = (z > tile) & (u >= -1e-5) & (v >= -1e-5) & (u + v <= 1.00001)
        np.copyto(tile, z, where=hit)
        ids[y0:y1, x0:x1][hit] = index
    return ids, depth


class Geometry:
    def __init__(self, xyz, normals, rgb, anchors):
        self.xyz, self.normals, self.rgb, self.anchors = xyz, normals, rgb, anchors
        self.structure_hash = digest(xyz.astype("<f4").tobytes())
        self.hash = digest(xyz.astype("<f4").tobytes() + rgb.astype(np.uint8).tobytes())
        self.lightmaps = {}

    def glb(self):
        """Self-contained right-handed mesh. No URLs, executable code, or external buffers."""
        positions = self.xyz.reshape(-1, 3)
        colors = np.where(
            self.rgb <= 10.31475, self.rgb / 3294.6, ((self.rgb / 255 + 0.055) / 1.055) ** 2.4
        )
        arrays = [positions, self.normals.repeat(3, axis=0), colors.repeat(3, axis=0)]
        data = b"".join(a.astype("<f4").tobytes() for a in arrays)
        size = positions.size * 4
        doc = {
            "asset": {"version": "2.0", "generator": "WorkLoom Assets"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0, "extras": {"anchors": self.anchors}}],
            "meshes": [
                {
                    "primitives": [
                        {"attributes": {"POSITION": 0, "NORMAL": 1, "COLOR_0": 2}, "material": 0}
                    ]
                }
            ],
            "materials": [
                {"pbrMetallicRoughness": {"metallicFactor": 0.05, "roughnessFactor": 0.74}}
            ],
            "buffers": [{"byteLength": len(data)}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": i * size, "byteLength": size, "target": 34962}
                for i in range(3)
            ],
            "accessors": [
                {
                    "bufferView": i,
                    "componentType": 5126,
                    "count": len(a),
                    "type": "VEC3",
                    "min": a.min(axis=0).tolist(),
                    "max": a.max(axis=0).tolist(),
                }
                for i, a in enumerate(arrays)
            ],
        }
        scene = json.dumps(doc, separators=(",", ":")).encode()
        scene += b" " * (-len(scene) % 4)
        return (
            struct.pack("<4sIII4s", b"glTF", 2, 28 + len(data) + len(scene), len(scene), b"JSON")
            + scene
            + struct.pack("<I4s", len(data), b"BIN\0")
            + data
        )

    def lightmap(self, night):
        if night not in self.lightmaps:
            light = frame(115, 34) if night else frame(-48, 55)
            world = self.xyz @ light.T
            minimum, h = world.min(axis=(0, 1)), world.max(axis=(0, 1))
            scale = 760 / max(h[:2] - minimum[:2])
            screen = (world - minimum) * scale + 3
            _, depth = raster(screen, self.normals @ light.T, 768, 768)
            self.lightmaps[night] = (light, scale, minimum, depth)
        return self.lightmaps[night]

    def render(
        self, angle, elevation, size, center, span, night=False, transparent=False, with_depth=False
    ):
        w, h = size
        aa = 2 if w * h <= 900000 else 1
        W, H = w * aa, h * aa
        camera = frame(angle, elevation)
        focus = np.array(center, np.float32)
        scale = min(W / span[0], H / span[1])
        axes = np.array([scale, -scale, scale], np.float32)
        offset = np.array([W / 2, H / 2, 0], np.float32)
        image_xyz = ((self.xyz - focus) @ camera.T) * axes + offset
        normals = self.normals @ camera.T
        ids, depth = raster(image_xyz, normals, W, H)
        light, factor, origin, light_depth = self.lightmap(night)
        key = (self.normals @ light[2]).clip(0, 1)[:, None]
        rim = (1 - normals[:, 2, None].clip(0, 1)) ** 3
        up = self.normals[:, 1, None]
        if night:
            ambient = (0.75 + up * 0.15) * np.array([0.34, 0.51, 0.89])
            sun = np.array([0.4, 0.58, 0.85])
            top, base = "151a3e", "6787b8"
        else:
            ambient = (0.83 + up * 0.1) * np.array([0.91, 0.91, 0.96])
            sun = np.array([0.44, 0.37, 0.29])
            top, base = "9ed7e2", "fff1d7"
        highlight = rim * np.array([17, 20, 23])
        base_colors = self.rgb * ambient + highlight
        lit = self.rgb * key * sun
        glowing = np.all(self.rgb == color("ffe39c"), axis=1)
        base_colors[glowing] = color("ffcd65" if night else "fff1c8")
        row = np.linspace(color(top), color(base), H)[:, None, :]
        buf = np.zeros((H, W, 4), np.uint8)
        if not transparent:
            buf[:, :, :3] = row
            buf[:, :, 3] = 255
        # Limit working memory independently of the supersampled canvas size.
        for start in range(0, H, 128):
            y, x = np.nonzero(ids[start : start + 128] >= 0)
            y += start
            idx = ids[y, x]
            point = (np.stack([x, y, depth[y, x]], axis=1).astype(np.float32) - offset) / axes
            lightpos = ((point @ camera + focus - origin) @ light.T) * factor + 3
            sx, sy = lightpos[:, :2].round().astype(int).clip(0, 767).T
            bias = 1.7 / np.maximum(key[idx, 0], 0.18)
            is_lit = lightpos[:, 2] + bias >= light_depth[sy, sx]
            rgb = base_colors[idx] + lit[idx] * is_lit[:, None]
            buf[y, x, :3] = rgb.clip(0, 255)
            buf[y, x, 3] = 255
        if night:
            from PIL import ImageFilter

            lamps = np.where((ids >= 0) & glowing[ids], 255, 0).astype(np.uint8)
            glow = np.asarray(
                Image.fromarray(lamps).filter(ImageFilter.GaussianBlur(max(W, H) / 87))
            )
            for channel, amount in enumerate((0.70, 0.29, 0.08)):
                buf[:, :, channel] = np.clip(buf[:, :, channel] + glow * amount, 0, 255)
        image = Image.fromarray(buf)
        if aa > 1:
            image = image.resize(size, Image.Resampling.LANCZOS)
        projection = {}
        for name, anchor in self.anchors.items():
            p = ((np.array(anchor) - focus) @ camera.T) * axes + offset
            projection[name] = [round(float(p[0] / W), 5), round(float(p[1] / H), 5)]
        z_image = None
        if with_depth:
            far, near = image_xyz[:, :, 2].min(), image_xyz[:, :, 2].max()
            pixels = np.clip(1 + 254 * (depth - far) / (near - far), 0, 255).astype(np.uint8)
            z_image = Image.fromarray(pixels).resize(size, Image.Resampling.NEAREST)
        return (
            image,
            z_image,
            {
                "geometryHash": self.hash,
                "structureHash": self.structure_hash,
                "triangles": len(self.xyz),
                "projection": projection,
                "anchors": self.anchors,
                "camera": {
                    "yaw": angle,
                    "elevation": elevation,
                    "pixelsPerUnit": scale / aa,
                    "target": center,
                    "type": "orthographic",
                },
            },
        )

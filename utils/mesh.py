from itertools import chain

import numpy as np
from mathutils import kdtree


def _key_points(kb):
    """Prefer ShapeKey.points: it is copied in one block, `data` goes element by element (~200x slower)."""
    points = kb.points
    return points if len(points) == len(kb.data) else kb.data


def read_key_co(kb):
    """Shape key coordinates as a float32 (N, 3) array"""
    points = _key_points(kb)
    co = np.empty(len(points) * 3, dtype=np.float32)
    points.foreach_get("co", co)
    return co.reshape(-1, 3)


def write_key_co(kb, co):
    _key_points(kb).foreach_set("co", np.ascontiguousarray(co, dtype=np.float32).ravel())


def get_dependent_keys(shape_keys, kb):
    """Keys that are directly or indirectly relative to kb"""
    if not shape_keys.use_relative:
        return []
    key_blocks = shape_keys.key_blocks
    relatives = [(key, key.name, key.relative_key.name if key.relative_key else None) for key in key_blocks]
    marked = {kb.name}
    updated = True
    while updated:
        updated = False
        for _, name, relative_name in relatives:
            if name not in marked and relative_name in marked:
                marked.add(name)
                updated = True
    return [key for key, name, _ in relatives if name in marked and name != kb.name]


def write_shape_co(obj, kb, co):
    """Edit a shape the way leaving Edit Mode does: dependent keys keep their offset from it,
    and the mesh itself follows the reference key."""
    shape_keys = obj.data.shape_keys
    delta = co - read_key_co(kb)
    if delta.any():
        for key in get_dependent_keys(shape_keys, kb):
            write_key_co(key, read_key_co(key) + delta)
    write_key_co(kb, co)
    if kb == shape_keys.reference_key:
        obj.data.vertices.foreach_set("co", np.ascontiguousarray(co, dtype=np.float32).ravel())


class NearestPoints:
    """Nearest point lookup that returns what a KDTree would.

    On a symmetric mesh nearly every query coincides with a point, so those are resolved
    by hashing the coordinates and only the remaining ones need the tree.
    """

    def __init__(self, points):
        self.points = np.ascontiguousarray(points, dtype=np.float32)
        self._tree = None

    @property
    def tree(self):
        if self._tree is None:
            self._tree = kdtree.KDTree(len(self.points))
            insert = self._tree.insert
            for i, co in enumerate(self.points.tolist()):
                insert(co, i)
            self._tree.balance()
        return self._tree

    @staticmethod
    def _hash(co):
        bits = (co + 0.0).view(np.uint32).astype(np.uint64)  # + 0.0 turns -0.0 into 0.0
        return bits[:, 0] * 0x9E3779B97F4A7C15 + bits[:, 1] * 0xC2B2AE3D27D4EB4F + bits[:, 2] * 0x165667B19E3779F9

    def find(self, queries):
        """Index of the nearest point and its distance, for each query"""
        queries = np.ascontiguousarray(queries, dtype=np.float32)
        indices = np.full(len(queries), -1, dtype=np.int32)
        if len(self.points):
            hashes = self._hash(self.points)
            order = np.argsort(hashes)
            hashes = hashes[order]
            # Coincident points are ambiguous, leave the choice to the tree.
            unique = np.ones(len(hashes), dtype=bool)
            repeated = hashes[1:] == hashes[:-1]
            unique[1:][repeated] = False
            unique[:-1][repeated] = False

            slots = np.minimum(np.searchsorted(hashes, self._hash(queries)), len(hashes) - 1)
            candidates = order[slots]
            exact = unique[slots] & (self.points[candidates] == queries).all(axis=1)
            indices[exact] = candidates[exact]

        distances = np.zeros(len(queries))
        rest = np.flatnonzero(indices < 0)
        if len(rest):
            find = self.tree.find
            found = [find(co) for co in queries[rest].tolist()]
            indices[rest] = [-1 if hit[1] is None else hit[1] for hit in found]
            distances[rest] = [np.inf if hit[2] is None else hit[2] for hit in found]
        return indices, distances


def find_mirror_indices(co, threshold=0.0001, axis=0):
    """Index of each vertex's mirrored counterpart, -1 where there is none"""
    mirrored = co.copy()
    mirrored[:, axis] *= -1
    indices, distances = NearestPoints(co).find(mirrored)
    indices[distances >= threshold] = -1
    return indices


def mirror_shape(basis_co, shape_co, mirror_indices):
    """Shape with its deformation mirrored on X. Vertices without a counterpart return to the Basis."""
    result = basis_co.copy()
    valid = mirror_indices != -1
    sources = mirror_indices[valid]
    deform = shape_co[sources] - basis_co[sources]
    deform[:, 0] *= -1
    result[valid] += deform
    return result


def read_bmesh_co(bm, layer=None):
    """BMesh vertex coordinates (or those of a shape layer) as a float32 (N, 3) array"""
    vectors = [v.co for v in bm.verts] if layer is None else [v[layer] for v in bm.verts]
    try:
        co = np.frombuffer(bytearray().join(vectors), dtype=np.float32)
    except TypeError:  # Vector has no buffer protocol before Blender 5.1
        co = np.fromiter(chain.from_iterable([v[:] for v in vectors]), dtype=np.float32, count=len(vectors) * 3)
    return co.reshape(-1, 3)


def add_mirror_selection(co, selected):
    """Extend a selection mask with the X-mirrored vertices"""
    indices = np.flatnonzero(selected)
    if len(indices):
        mirrored = co[indices]
        mirrored[:, 0] *= -1
        found, distances = NearestPoints(co).find(mirrored)
        selected[found[distances < 0.0001]] = True


def set_bmesh_selection(bm, selected):
    for v, select in zip(bm.verts, selected.tolist()):
        v.select = select


def find_x_mirror_vert_pairs(bm, selected_verts) -> dict:
    """X軸に対称な頂点のペアを見つける"""
    kd = kdtree.KDTree(len(bm.verts))
    for i, v in enumerate(bm.verts):
        kd.insert(v.co, i)
    kd.balance()

    mirror_verts = {}
    for v in selected_verts:
        result = None
        mirror_co = v.co.copy()
        mirror_co.x = -mirror_co.x
        _, index, dist = kd.find(mirror_co)
        if dist < 0.0001:
            mirror_vert = bm.verts[index]
            if mirror_vert not in selected_verts:
                result = mirror_vert

        mirror_verts[v] = result

    return mirror_verts


# def create_selection_mask(obj, is_edit, mirror=True):
#     """選択された頂点のマスクを作成"""
#     v_len = len(obj.data.vertices)
#     bm = bmesh.new()
#     bm.from_mesh(obj.data)
#     bm.verts.ensure_lookup_table()
#     if is_edit:
#         selected_verts = {v for v in bm.verts if v.select}
#         if mirror and obj.use_mesh_mirror_x and selected_verts:
#             selected_verts.update(find_x_mirror_verts(bm, selected_verts))
#         selected_verts = [v.index for v in selected_verts]
#         if not selected_verts:
#             selected_mask = np.ones(v_len, dtype=bool)
#         else:
#             selected_mask = np.zeros(v_len, dtype=bool)
#             selected_mask[selected_verts] = True
#     else:
#         selected_mask = np.ones(v_len, dtype=bool)
#     bm.free()
#     return selected_mask

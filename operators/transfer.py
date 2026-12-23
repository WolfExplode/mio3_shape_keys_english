import time
import bpy
import numpy as np
from bpy.types import Context, PropertyGroup
from bpy.props import BoolProperty, FloatProperty, StringProperty, EnumProperty, CollectionProperty
from bpy.app.translations import pgettext_rpt

try:
    from scipy.spatial import cKDTree
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False

from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.interpolate import poly_3d_calc
from ..classes.operator import Mio3SKGlobalOperator
from ..globals import DEBUG
from ..utils.ext_data import refresh_data, transfer_ext_data, add_ext_data
from ..utils.mesh import NearestPoints, read_key_co, write_key_co


def _transfer_native_properties(source_kb, target_kb, target_obj):
    """Copy Blender shape key properties: mute, interpolation, slider range, lock_shape, vertex_group."""
    target_kb.mute = source_kb.mute
    target_kb.interpolation = source_kb.interpolation
    target_kb.slider_min = source_kb.slider_min
    target_kb.slider_max = source_kb.slider_max
    target_kb.lock_shape = source_kb.lock_shape
    if source_kb.vertex_group and source_kb.vertex_group in target_obj.vertex_groups:
        target_kb.vertex_group = source_kb.vertex_group


def _transfer_driver(source_kb, target_kb, source_obj, target_obj):
    """Copy driver from source shape key to target. Remaps variable targets from source_obj to target_obj."""
    src_key = source_obj.data.shape_keys
    tgt_key = target_obj.data.shape_keys
    if not src_key or not src_key.animation_data:
        return False
    data_path = f'key_blocks["{source_kb.name}"].value'
    src_fc = None
    for fc in src_key.animation_data.drivers:
        if fc.data_path == data_path:
            src_fc = fc
            break
    if not src_fc:
        return False
    if target_kb.driver_remove("value"):
        pass
    if not tgt_key.animation_data:
        tgt_key.animation_data_create()
    new_fc = tgt_key.animation_data.drivers.from_existing(src_driver=src_fc)
    if target_kb.name != source_kb.name:
        new_fc.data_path = f'key_blocks["{target_kb.name}"].value'
    for var in new_fc.driver.variables:
        for t in var.targets:
            if t.id == source_obj:
                t.id = target_obj
    return True


class OBJECT_PG_mio3sk_check_vertex_group(PropertyGroup):
    selected: BoolProperty(name="Selected", default=False)


class OBJECT_OT_mio3sk_shape_transfer(Mio3SKGlobalOperator):
    bl_idname = "object.mio3sk_shape_transfer"
    bl_label = "Transfer shape as shape key"
    bl_description = "Transfer shapes from other object to active object"
    bl_options = {"REGISTER", "UNDO"}

    method: EnumProperty(
        items=[("MESH", "Merge mesh shape", ""), ("KEY", "Active Shape Key", "")],
        options={"HIDDEN", "SKIP_SAVE"},
    )
    transfer: EnumProperty(
        items=[
            ("STANDARD", "Standard", "Transfer with same vertex count"),
            ("SMART", "Smart mapping", "Interpolate transfer for meshes with different vertex counts"),
        ],
    )
    mapping_mode: EnumProperty(
        name="Mapping method",
        items=[
            ("POSITION", "Basis position", "Map by Basis position (default)"),
            ("SHAPE_POSITION", "Shape position", "Map by current shape position"),
            ("UV", "UV", "Map by UV position"),
            ("INDEX", "Index", "Map by vertex index"),
        ],
    )
    target: EnumProperty(
        name="Target",
        items=[("ACTIVE", "Active Shape Key", ""), ("ALL", "All", ""), ("SELECTED", "Selected keys on source", "")],
    )
    threshold: FloatProperty(name="Threshold", default=0.004, min=0.0, max=1.0, precision=3)
    threshold_uv: FloatProperty(name="Threshold", default=0.0001, min=0.0, max=1.0, precision=4)
    scale_normalize: BoolProperty(name="Scale correction", default=False, description="Correct when scale differs")
    delta_keys_only: BoolProperty(name="Transfer keys with delta only", default=False)
    override_existing: BoolProperty(
        name="Override existing shape keys",
        description="Replace data of existing shape keys with the same name. When disabled, skip keys that already exist on target",
        default=True,
    )
    transfer_properties: BoolProperty(
        name="Transfer Properties",
        description="Copy shape key properties (mute, slider range, vertex group, tags, composer rules) from source",
        default=False,
    )
    transfer_drivers: BoolProperty(
        name="Transfer Drivers",
        description="Copy drivers from source shape keys. Variable targets pointing to source object are remapped to target object",
        default=False,
    )
    vertex_groups: CollectionProperty(name="Vertex Groups", type=OBJECT_PG_mio3sk_check_vertex_group)
    mapping_mask: StringProperty(
        name="Mapping mask",
        default="",
        description="Source vertices used for position mapping. Empty uses all vertices.",
    )
    mapping_mask_invert: BoolProperty(name="Invert", default=False)

    @classmethod
    def description(cls, context, properties):
        if properties.method == "MESH":
            return "Transfer shape from another object to the active object"

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and obj.mode == "OBJECT"

    def get_objects(self, context):
        selected_objects = context.selected_objects
        if len(selected_objects) != 2:
            return None, None
        target_obj = context.active_object
        source_obj = selected_objects[0] if selected_objects[0] != target_obj else selected_objects[1]
        return source_obj, target_obj

    def invoke(self, context: Context, event):
        source_obj, target_obj = self.get_objects(context)
        if not source_obj or not target_obj:
            self.report({"ERROR"}, pgettext_rpt("Select two objects"))
            return {"CANCELLED"}

        if self.method == "MESH":
            self.target = "ACTIVE"

        source_len = len(source_obj.data.vertices)
        target_len = len(target_obj.data.vertices)
        if source_len != target_len:
            self.transfer = "SMART"

        source_basis_co = np.empty((source_len, 3), dtype=np.float32)
        target_basis_co = np.empty((target_len, 3), dtype=np.float32)
        source_obj.data.vertices.foreach_get("co", source_basis_co.ravel())
        target_obj.data.vertices.foreach_get("co", target_basis_co.ravel())
        source_range = np.ptp(source_basis_co, axis=0)
        target_range = np.ptp(target_basis_co, axis=0)
        source_scale = float(source_range.max())
        target_scale = float(target_range.max())
        need_scale_normalize = source_scale == 0.0 or target_scale == 0.0 or abs(1.0 - source_scale / target_scale) > 0.05
        self.scale_normalize = need_scale_normalize

        self.vertex_groups.clear()
        for vg in source_obj.vertex_groups:
            item = self.vertex_groups.add()
            item.name = vg.name

        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        self.start_time()
        t0 = time.perf_counter()

        source_obj, target_obj = self.get_objects(context)
        if not source_obj or not target_obj:
            return {"CANCELLED"}

        if self.mapping_mode == "UV" and (not source_obj.data.uv_layers.active or not target_obj.data.uv_layers.active):
            self.report({"ERROR"}, pgettext_rpt("Both objects need UV map"))
            return {"CANCELLED"}

        if self.method == "KEY" and not source_obj.data.shape_keys:
            self.method = "MESH"

        source_len = len(source_obj.data.vertices)
        target_len = len(target_obj.data.vertices)

        if self.transfer == "STANDARD":
            if source_len != target_len:
                self.report({"ERROR"}, pgettext_rpt("Use smart mapping for meshes with different vertex counts"))
                return {"CANCELLED"}
            self._standard_prosess(context)
            refresh_data(context, target_obj, check=True, group=True)
            self.print_time()
            return {"FINISHED"}

        if not target_obj.data.shape_keys:
            target_obj.shape_key_add(name="Basis", from_mix=False)

        source_active_shape_key_index = source_obj.active_shape_key_index

        target_basis_co = self._read_co(target_obj.data.vertices, target_len)
        if self.mapping_mode == "SHAPE_POSITION":
            target_tmp_key = target_obj.shape_key_add(name="__TMP__", from_mix=True)
            target_mapping_co = read_key_co(target_tmp_key)
            target_obj.shape_key_remove(target_tmp_key)
        else:
            target_mapping_co = target_basis_co

        source_tmp_key = None
        if self.method == "MESH":
            source_tmp_key = source_obj.shape_key_add(name="__TMP__", from_mix=True)

        source_basis_co = read_key_co(source_obj.data.shape_keys.reference_key)

        source_size = np.ptp(source_basis_co, axis=0)
        target_size = np.ptp(target_basis_co, axis=0)
        source_scale = float(source_size.max())
        target_scale = float(target_size.max())
        scale_factors = np.divide(target_size, source_size, out=np.ones_like(source_size), where=source_size > 1e-6)

        if DEBUG:
            print("[transfer] setup + basis: {:.3f}s".format(time.perf_counter() - t0))
        t_map = time.perf_counter()

        if self.mapping_mode == "INDEX":
            direct, interp = self._mapping_by_index(source_len, target_len)
        elif self.mapping_mode == "UV":
            direct, interp = self._mapping_by_uv(source_obj, target_obj)
        else:
            if DEBUG:
                print("[transfer] mapping backend: scipy cKDTree" if _HAS_SCIPY else "[transfer] mapping backend: mathutils KDTree")
            direct, interp = self._mapping_by_position(
                source_obj, source_basis_co, target_mapping_co, source_scale, target_scale
            )

        if DEBUG:
            direct_count = len(direct[0]) if direct is not None else 0
            interp_count = len(interp[0]) if interp is not None else 0
            print("[transfer] mapping: {:.3f}s (direct={}, interp={})".format(
                time.perf_counter() - t_map, direct_count, interp_count
            ))

        if source_tmp_key is not None:
            target_keys = [source_tmp_key]
            new_key_name = source_obj.name
        elif self.target == "ACTIVE":
            target_keys = [source_obj.active_shape_key]
            new_key_name = None
        elif self.target == "ALL":
            target_keys = list(source_obj.data.shape_keys.key_blocks[1:])
            new_key_name = None
        else:
            selected_names = {ext.name for ext in source_obj.mio3sk.ext_data if ext.select}
            target_keys = [kb for kb in source_obj.data.shape_keys.key_blocks[1:] if kb.name in selected_names]
            new_key_name = None

        t_keys = time.perf_counter()
        last_processed_key = None
        processed_key_names = set()
        for kb in target_keys:
            source_shape_co = read_key_co(kb)
            source_diff = source_shape_co - source_basis_co

            try:
                new_key_co = self._transfer_shape(
                    direct,
                    interp,
                    source_shape_co,
                    target_basis_co,
                    source_diff,
                    scale_factors,
                )
                if self.delta_keys_only:
                    if np.allclose(new_key_co, target_basis_co, atol=1e-6):
                        continue

                key_name = new_key_name or kb.name
                existing_key = target_obj.data.shape_keys.key_blocks.get(key_name)
                if existing_key is not None and not self.override_existing:
                    continue
                if existing_key is not None:
                    new_key = existing_key
                else:
                    new_key = target_obj.shape_key_add(name=key_name, from_mix=False)

                write_key_co(new_key, new_key_co)
                new_key.value = 0.0

                if self.transfer_properties:
                    _transfer_native_properties(kb, new_key, target_obj)
                if self.transfer_drivers and self.method == "KEY":
                    _transfer_driver(kb, new_key, source_obj, target_obj)

                last_processed_key = new_key
                processed_key_names.add(key_name)
            except Exception as e:
                self.report({"ERROR"}, str(e))

        if DEBUG:
            print("[transfer] key loop ({} keys): {:.3f}s".format(
                len(target_keys), time.perf_counter() - t_keys
            ))

        if source_tmp_key is not None:
            source_obj.shape_key_remove(source_tmp_key)
            source_obj.active_shape_key_index = source_active_shape_key_index

        if last_processed_key is not None:
            target_obj.active_shape_key_index = target_obj.data.shape_keys.key_blocks.find(last_processed_key.name)
        else:
            target_obj.active_shape_key_index = len(target_obj.data.shape_keys.key_blocks) - 1

        refresh_data(context, target_obj, check=True, group=True)

        if self.transfer_properties and self.method == "KEY":
            target_key_blocks = target_obj.data.shape_keys.key_blocks
            source_prop = source_obj.mio3sk
            target_prop = target_obj.mio3sk
            for kb in target_keys:
                if kb.name not in processed_key_names:
                    continue
                source_ext = source_prop.ext_data.get(kb.name)
                target_ext = target_prop.ext_data.get(kb.name)
                transfer_ext_data(source_ext, target_ext, target_key_blocks)
            refresh_data(context, target_obj, group=True, composer=True)

        if DEBUG:
            print("[transfer] TOTAL: {:.3f}s".format(time.perf_counter() - t0))
        self.print_time()
        return {"FINISHED"}

    def _transfer_shape(self, direct, interp, source_shape_co, target_basis_co, source_diff, scale_factors):
        new_key_co = target_basis_co.copy()

        if direct is not None:
            t_idx, s_idx = direct
            if self.method == "KEY":
                diff = source_diff[s_idx]
                if self.scale_normalize or self.method == "MESH":
                    diff = diff * scale_factors
                new_key_co[t_idx] = target_basis_co[t_idx] + diff
            else:
                new_key_co[t_idx] = source_shape_co[s_idx]

        if interp is not None:
            t_idx, s_table, w_table = interp
            w3 = w_table[:, :, None]
            if self.method == "KEY":
                gathered = source_diff[s_table]
                if self.scale_normalize or self.method == "MESH":
                    gathered = gathered * scale_factors
                new_key_co[t_idx] = target_basis_co[t_idx] + (gathered * w3).sum(axis=1)
            else:
                new_key_co[t_idx] = (source_shape_co[s_table] * w3).sum(axis=1)

        return new_key_co

    def _mapping_by_position(self, source_obj, source_co, target_co, source_scale, target_scale):
        threshold = self.threshold

        use_normalize = self.scale_normalize or self.method == "MESH"
        if use_normalize and (source_scale <= 1e-8 or target_scale <= 1e-8):
            use_normalize = False
        if use_normalize:
            source_co = (source_co - source_co.mean(axis=0)) / source_scale
            target_co = (target_co - target_co.mean(axis=0)) / target_scale

        vg = source_obj.vertex_groups.get(self.mapping_mask) if self.mapping_mask else None
        mapping_indices = None
        if vg is not None:
            gidx = vg.index
            has_weight = [any(g.group == gidx and g.weight > 0 for g in v.groups) for v in source_obj.data.vertices]
            mapping_indices = np.flatnonzero(np.array(has_weight, dtype=bool) != self.mapping_mask_invert)

        if _HAS_SCIPY and vg is None:
            return self._mapping_by_position_scipy(source_co, target_co, threshold)

        if mapping_indices is None or not len(mapping_indices):
            mapping_indices = np.arange(len(source_co))

        points = NearestPoints(source_co[mapping_indices])
        nearest, dists = points.find(target_co)
        is_direct = dists <= threshold
        direct_t = np.flatnonzero(is_direct)
        rest = np.flatnonzero(~is_direct)

        s_table, dists = self._find_neighbors(points, target_co[rest], 8)
        dists = np.maximum(dists, 1e-8)
        weights = 1.0 / (dists * dists)
        weights[weights <= weights.max(axis=1, initial=0.0, keepdims=True) * 0.01] = 0.0

        return (
            self._pack_direct(direct_t, mapping_indices[nearest[is_direct]]),
            self._pack_interp(rest, mapping_indices[s_table], weights),
        )

    def _mapping_by_position_scipy(self, source_co, target_co, threshold):
        tree = cKDTree(source_co)
        dists, nearest = tree.query(target_co, k=1)
        is_direct = dists <= threshold
        direct_t = np.flatnonzero(is_direct)
        rest = np.flatnonzero(~is_direct)

        interp = None
        if len(rest):
            dists, s_table = tree.query(target_co[rest], k=8)
            # Missing neighbors are reported with an infinite distance and an out of range index.
            missing = np.isinf(dists)
            s_table = np.where(missing, 0, s_table)
            dists = np.where(missing, 0.0, dists).astype(np.float32)
            norm_d = dists / (dists.max(axis=1, keepdims=True) + 1e-6)
            weights = np.exp(-4.0 * norm_d * norm_d)
            weights[missing] = 0.0
            weights[weights <= weights.max(axis=1, keepdims=True) * 0.1] = 0.0
            interp = self._pack_interp(rest, s_table, weights)

        return self._pack_direct(direct_t, nearest[is_direct]), interp

    def _mapping_by_uv(self, source_obj, target_obj):
        # Use the UVs of face corners: averaged per vertex, seam vertices would land between their islands.
        source_verts, source_uvs = self._read_corner_uvs(source_obj.data)
        target_verts, target_uvs = self._read_corner_uvs(target_obj.data)

        # Every corner of a target vertex lies on the surface, any of them will do. Loose vertices have none.
        target_verts, corners = np.unique(target_verts, return_index=True)
        target_uvs = target_uvs[corners]

        # 同じ頂点の同じUVは1つにまとめる
        points = np.unique(np.column_stack((source_verts, source_uvs)), axis=0)
        nearest, dists = NearestPoints(points[:, 1:]).find(target_uvs)
        is_direct = dists <= self.threshold_uv

        return (
            self._pack_direct(target_verts[is_direct], points[nearest[is_direct], 0].astype(np.int32)),
            self._interpolate_by_uv(source_obj.data, source_uvs, target_verts[~is_direct], target_uvs[~is_direct]),
        )

    def _interpolate_by_uv(self, source_mesh, source_uvs, target_verts, target_uvs):
        """ソースのUV三角形上の最も近い点から補間する"""
        source_mesh.calc_loop_triangles()
        tri_count = len(source_mesh.loop_triangles)
        if not tri_count or not len(target_verts):
            return None

        tri_corners = np.empty((tri_count, 3), dtype=np.int32)
        tri_verts = np.empty((tri_count, 3), dtype=np.int32)
        source_mesh.loop_triangles.foreach_get("loops", tri_corners.ravel())
        source_mesh.loop_triangles.foreach_get("vertices", tri_verts.ravel())

        source_co = [Vector(co) for co in source_uvs.tolist()]
        triangles = tri_corners.tolist()
        find_nearest = BVHTree.FromPolygons(source_co, triangles, all_triangles=True).find_nearest

        s_table = np.empty((len(target_verts), 3), dtype=np.int32)
        weights = np.empty((len(target_verts), 3), dtype=np.float32)
        for i, uv in enumerate(target_uvs.tolist()):
            location, _, tri_index, _ = find_nearest(uv)
            s_table[i] = tri_verts[tri_index]
            weights[i] = poly_3d_calc([source_co[corner] for corner in triangles[tri_index]], location)

        return self._pack_interp(target_verts, s_table, weights)

    @staticmethod
    def _read_corner_uvs(mesh):
        """面コーナーごとの頂点インデックスとUV座標 (u, v, 0)"""
        corner_verts = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", corner_verts)
        uvs = np.empty((len(mesh.loops), 2), dtype=np.float32)
        mesh.uv_layers.active.data.foreach_get("uv", uvs.ravel())
        return corner_verts, np.pad(uvs, ((0, 0), (0, 1)))

    @staticmethod
    def _find_neighbors(points, queries, count):
        """最も近い count 個の点のインデックスと距離のテーブル"""
        count = min(count, len(points.points))
        if not len(queries) or not count:
            return np.zeros((len(queries), count), dtype=np.int32), np.zeros((len(queries), count), dtype=np.float32)
        find_n = points.tree.find_n
        found = [hit for co in queries.tolist() for hit in find_n(co, count)]
        s_table = np.array([hit[1] for hit in found], dtype=np.int32).reshape(-1, count)
        dists = np.array([hit[2] for hit in found], dtype=np.float32).reshape(-1, count)
        return s_table, dists

    @staticmethod
    def _mapping_by_index(source_len, target_len):
        n = min(source_len, target_len)
        idx = np.arange(n, dtype=np.int32)
        return (idx, idx.copy()), None

    @staticmethod
    def _read_co(data_block, n):
        arr = np.empty(n * 3, dtype=np.float32)
        data_block.foreach_get("co", arr)
        return arr.reshape(-1, 3)

    @staticmethod
    def _pack_interp(t_idx, s_table, weights):
        totals = weights.sum(axis=1, keepdims=True)
        valid = totals[:, 0] > 0.0
        if not valid.any():
            return None
        return t_idx[valid], s_table[valid], (weights[valid] / totals[valid]).astype(np.float32)

    @staticmethod
    def _pack_direct(t_idx, s_idx):
        return (t_idx, s_idx) if len(t_idx) else None

    def _standard_prosess(self, context):
        try:
            if self.method == "MESH":
                result = bpy.ops.object.join_shapes()
            else:
                result = bpy.ops.object.shape_key_transfer()
            if result != {"FINISHED"}:
                raise RuntimeError(pgettext_rpt("Use smart mapping for meshes with different vertex counts"))
        except Exception as e:
            self.report({"ERROR"}, pgettext_rpt("Standard mode error: {}").format(str(e)))
            return {"FINISHED"}

    def draw(self, context):
        layout = self.layout
        layout.use_property_decorate = False
        layout.prop(self, "transfer", expand=True)
        layout.use_property_split = True
        if self.method == "KEY":
            layout.prop(self, "target")
        col = layout.column()
        if self.transfer != "SMART":
            col.enabled = False
        col.prop(self, "mapping_mode", expand=True)
        if self.mapping_mode == "UV":
            col.prop(self, "threshold_uv")
        else:
            col.prop(self, "threshold")
        col.prop(self, "scale_normalize")
        col.prop(self, "delta_keys_only")
        col.prop(self, "override_existing")
        row = col.row()
        if self.mapping_mode not in {"POSITION", "SHAPE_POSITION"}:
            row.enabled = False
        row.prop_search(self, "mapping_mask", self, "vertex_groups", icon="GROUP_VERTEX")
        row.prop(self, "mapping_mask_invert", text="", icon="ARROW_LEFTRIGHT")
        if self.method == "KEY":
            layout.prop(self, "transfer_properties")
            layout.prop(self, "transfer_drivers")


class OBJECT_OT_mio3sk_join_mesh_shape(OBJECT_OT_mio3sk_shape_transfer):
    bl_idname = "object.mio3sk_join_mesh_shape"
    bl_label = "Transfer shape as shape key"

    def invoke(self, context: Context, event):
        self.method = "MESH"
        return super().invoke(context, event)


class OBJECT_OT_mio3sk_transfer_shape_key(OBJECT_OT_mio3sk_shape_transfer):
    bl_idname = "object.mio3sk_transfer_shape_key"
    bl_label = "Transfer Shape Key"

    def invoke(self, context: Context, event):
        self.method = "KEY"
        return super().invoke(context, event)


class OBJECT_OT_mio3sk_transfer_properties(OBJECT_OT_mio3sk_shape_transfer):
    bl_idname = "object.mio3sk_transfer_properties"
    bl_label = "Transfer Shape Key Properties"
    bl_description = "Only if both objects share a shape key of the same name, and does not override the shape keys themselves"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context: Context, event):
        return self.execute(context)

    def execute(self, context):
        self.start_time()
        source_obj, target_obj = self.get_objects(context)
        if not source_obj or not target_obj:
            self.report({"ERROR"}, pgettext_rpt("Select two objects"))
            return {"CANCELLED"}

        if not source_obj.data.shape_keys or not target_obj.data.shape_keys:
            self.report({"ERROR"}, pgettext_rpt("Both objects need shape keys"))
            return {"CANCELLED"}

        source_keys = set(source_obj.data.shape_keys.key_blocks.keys())
        target_keys = set(target_obj.data.shape_keys.key_blocks.keys())
        common_names = source_keys & target_keys

        if not common_names:
            self.report({"WARNING"}, pgettext_rpt("No matching shape key names between objects"))
            return {"CANCELLED"}

        refresh_data(context, source_obj, check=True)
        refresh_data(context, target_obj, check=True)

        target_key_blocks = target_obj.data.shape_keys.key_blocks
        source_key_blocks = source_obj.data.shape_keys.key_blocks
        source_prop = source_obj.mio3sk
        target_prop = target_obj.mio3sk

        missing_target = {name for name in common_names if target_prop.ext_data.get(name) is None}
        if missing_target:
            add_ext_data(target_obj, missing_target)

        count = 0
        for name in common_names:
            transferred = False
            source_kb = source_key_blocks.get(name)
            target_kb = target_key_blocks.get(name)
            if source_kb and target_kb:
                _transfer_native_properties(source_kb, target_kb, target_obj)
                transferred = True

            source_ext = source_prop.ext_data.get(name)
            target_ext = target_prop.ext_data.get(name)
            if source_ext and target_ext:
                transfer_ext_data(source_ext, target_ext, target_key_blocks)
                transferred = True

            if transferred:
                count += 1

        refresh_data(context, target_obj, group=True, composer=True)
        self.report({"INFO"}, pgettext_rpt("Transferred properties for {} shape keys").format(count))
        self.print_time()
        return {"FINISHED"}


class OBJECT_OT_mio3sk_transfer_drivers(OBJECT_OT_mio3sk_shape_transfer):
    bl_idname = "object.mio3sk_transfer_drivers"
    bl_label = "Transfer Drivers"
    bl_description = "Copy drivers from source to target for matching shape key names. Variable targets pointing to source object are remapped to target object"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context: Context, event):
        return self.execute(context)

    def execute(self, context):
        self.start_time()
        source_obj, target_obj = self.get_objects(context)
        if not source_obj or not target_obj:
            self.report({"ERROR"}, pgettext_rpt("Select two objects"))
            return {"CANCELLED"}

        if not source_obj.data.shape_keys or not target_obj.data.shape_keys:
            self.report({"ERROR"}, pgettext_rpt("Both objects need shape keys"))
            return {"CANCELLED"}

        common_names = set(source_obj.data.shape_keys.key_blocks.keys()) & set(target_obj.data.shape_keys.key_blocks.keys())
        if not common_names:
            self.report({"WARNING"}, pgettext_rpt("No matching shape key names between objects"))
            return {"CANCELLED"}

        source_key_blocks = source_obj.data.shape_keys.key_blocks
        target_key_blocks = target_obj.data.shape_keys.key_blocks
        count = 0
        for name in common_names:
            source_kb = source_key_blocks.get(name)
            target_kb = target_key_blocks.get(name)
            if source_kb and target_kb and _transfer_driver(source_kb, target_kb, source_obj, target_obj):
                count += 1

        self.report({"INFO"}, pgettext_rpt("Transferred drivers for {} shape keys").format(count))
        self.print_time()
        return {"FINISHED"}


def register():
    bpy.utils.register_class(OBJECT_PG_mio3sk_check_vertex_group)
    bpy.utils.register_class(OBJECT_OT_mio3sk_shape_transfer)
    bpy.utils.register_class(OBJECT_OT_mio3sk_join_mesh_shape)
    bpy.utils.register_class(OBJECT_OT_mio3sk_transfer_shape_key)
    bpy.utils.register_class(OBJECT_OT_mio3sk_transfer_properties)
    bpy.utils.register_class(OBJECT_OT_mio3sk_transfer_drivers)


def unregister():
    bpy.utils.unregister_class(OBJECT_OT_mio3sk_transfer_drivers)
    bpy.utils.unregister_class(OBJECT_OT_mio3sk_transfer_properties)
    bpy.utils.unregister_class(OBJECT_OT_mio3sk_transfer_shape_key)
    bpy.utils.unregister_class(OBJECT_OT_mio3sk_join_mesh_shape)
    bpy.utils.unregister_class(OBJECT_OT_mio3sk_shape_transfer)
    bpy.utils.unregister_class(OBJECT_PG_mio3sk_check_vertex_group)

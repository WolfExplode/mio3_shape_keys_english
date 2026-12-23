from itertools import chain

import bpy
import bmesh
import numpy as np
from bpy.props import FloatProperty, EnumProperty
from ..classes.operator import Mio3SKOperator
from ..utils.mesh import add_mirror_selection, read_bmesh_co
from ..utils.utils import valid_shape_key


class MESH_OT_mio3sk_smooth_shape(Mio3SKOperator):
    bl_idname = "mesh.mio3sk_smooth_shape"
    bl_label = "Smooth shape keys"
    bl_description = "Partially smooth shape key (converges toward Basis)"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(
        options={"HIDDEN"},
        items=[("LAPLACIAN", "Laplacian", ""), ("SHAPE_KEY", "Shape Key", "")],
    )
    blend: FloatProperty(name="Blend", default=1, min=0, max=1, options={"HIDDEN"})
    iterations: EnumProperty(
        name="Repeat",
        default="1",
        items=[("1", "1", ""), ("3", "3", ""), ("5", "5", ""), ("10", "10", ""), ("20", "20", "")],
    )
    anti_bump: FloatProperty(name="Bump correction", default=0.5, min=0, max=1, step=5)

    def execute(self, context):
        self.start_time()
        obj = context.active_object

        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.ensure_lookup_table()
        bm.verts.index_update()

        selected = np.array([v.select for v in bm.verts], dtype=bool)

        basis_kb = obj.data.shape_keys.reference_key
        if not obj.data.shape_keys or basis_kb == obj.active_shape_key:
            self.mode = "LAPLACIAN"
            self.smooth_laplacian(bm, selected)
        else:
            self.mode = "SHAPE_KEY"
            if obj.use_mesh_mirror_x:
                add_mirror_selection(read_bmesh_co(bm), selected)
            active_kb = obj.active_shape_key

            basis_layer = bm.verts.layers.shape.get(basis_kb.name)
            shape_layer = bm.verts.layers.shape.get(active_kb.name)

            self.smooth_shape_key(bm, selected, basis_layer, shape_layer)

        obj.update_from_editmode()
        bm.normal_update()
        bmesh.update_edit_mesh(obj.data)

        self.print_time()
        return {"FINISHED"}

    @staticmethod
    def get_neighbors(bm, selected):
        """(隣接頂点のある選択頂点, 隣接頂点を連結した配列, 各頂点の開始位置, 隣接数)"""
        verts = bm.verts
        indices = np.flatnonzero(selected)
        neighbors = [[e.other_vert(v).index for e in v.link_edges] for v in map(verts.__getitem__, indices.tolist())]
        counts = np.array([len(n) for n in neighbors], dtype=np.intp)
        flat = np.fromiter(chain.from_iterable(neighbors), dtype=np.intp)
        targets = indices[counts > 0]
        counts = counts[counts > 0]
        return targets, flat, np.cumsum(counts) - counts, counts[:, None]

    def smooth_shape_key(self, bm, selected, basis_layer, shape_layer):
        targets, neighbors, starts, counts = self.get_neighbors(bm, selected)
        if not len(targets):
            return

        basis_co = read_bmesh_co(bm, basis_layer).astype(np.float64)
        offsets = read_bmesh_co(bm, shape_layer) - basis_co

        # 凸凹補正
        lengths = np.linalg.norm(offsets, axis=1)
        max_offset = max(lengths[selected].max(), 0.000001)
        factors = self.blend * (1.0 - lengths[targets] / max_offset * (1.0 - self.anti_bump))[:, None]

        for _ in range(int(self.iterations)):
            average = np.add.reduceat(offsets[neighbors], starts, axis=0) / counts
            offsets[targets] += (average - offsets[targets]) * factors

        self.write_co(bm, targets, basis_co[targets] + offsets[targets])

    def smooth_laplacian(self, bm, selected):
        targets, neighbors, starts, counts = self.get_neighbors(bm, selected)
        if not len(targets):
            return

        co = read_bmesh_co(bm).astype(np.float64)
        for _ in range(int(self.iterations)):
            average = np.add.reduceat(co[neighbors], starts, axis=0) / counts
            co[targets] += (average - co[targets]) * self.blend

        self.write_co(bm, targets, co[targets])

    @staticmethod
    def write_co(bm, indices, co):
        verts = bm.verts
        for i, new_co in zip(indices.tolist(), co.tolist()):
            verts[i].co = new_co

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj) and obj.mode == "EDIT"
    
    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "blend")
        layout.prop(self, "iterations")
        if self.mode == "SHAPE_KEY":
            layout.prop(self, "anti_bump")


def register():
    bpy.utils.register_class(MESH_OT_mio3sk_smooth_shape)


def unregister():
    bpy.utils.unregister_class(MESH_OT_mio3sk_smooth_shape)

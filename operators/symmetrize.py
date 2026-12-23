import bpy
import bmesh
import numpy as np
from bpy.props import FloatProperty, EnumProperty
from ..classes.operator import Mio3SKOperator
from ..utils.utils import is_local_obj, has_shape_key
from ..utils.mesh import find_mirror_indices, read_bmesh_co, read_key_co, write_shape_co


class MESH_OT_mio3sk_symmetrize(Mio3SKOperator):
    bl_idname = "mesh.mio3sk_symmetrize"
    bl_label = "Symmetrize shape keys"
    bl_description = (
        "Symmetrize selected verts"
    )
    bl_options = {"REGISTER", "UNDO"}

    direction: EnumProperty(
        name="Axis",
        items=[
            ("NEGATIVE_X", "-X → +X", ""),
            ("POSITIVE_X", "-X ← +X", ""),
            ("NEGATIVE_Y", "-Y → +Y", ""),
            ("POSITIVE_Y", "-Y ← +Y", ""),
            ("NEGATIVE_Z", "-Z → +Z", ""),
            ("POSITIVE_Z", "-Z ← +Z", ""),
        ],
        default="POSITIVE_X",
    )
    threshold: FloatProperty(name="Threshold", default=0.0001, min=0.00001, step=0.001, precision=4, options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and has_shape_key(obj) 

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        if not is_local_obj(obj) or not has_shape_key(obj):
            return {"CANCELLED"}

        is_edit = obj.mode == "EDIT"
        basis_kb = obj.data.shape_keys.reference_key
        active_kb = obj.active_shape_key

        if active_kb == basis_kb:
            return {"CANCELLED"}

        if obj. type == "LATTICE":
            self.lattice_symmetrize(obj)
            return {"FINISHED"}
        if obj.type != "MESH":
            return {"CANCELLED"}

        if not is_edit and obj.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        if is_edit:
            bm = bmesh.from_edit_mesh(obj.data)
            bm.verts.ensure_lookup_table()
            basis_layer = bm.verts.layers.shape.get(basis_kb.name)
            active_layer = bm.verts.layers.shape.get(active_kb.name)
            if not basis_layer or not active_layer:
                return {"CANCELLED"}

            selected = np.array([v.select for v in bm.verts], dtype=bool)
            dst, new_co = self.symmetrize(read_bmesh_co(bm, basis_layer), read_bmesh_co(bm, active_layer), selected)

            verts = bm.verts
            for i, co in zip(dst.tolist(), new_co.tolist()):
                verts[i].co = co
            bmesh.update_edit_mesh(obj.data)
        else:
            shape_co = read_key_co(active_kb)
            dst, new_co = self.symmetrize(read_key_co(basis_kb), shape_co)
            shape_co[dst] = new_co
            write_shape_co(obj, active_kb, shape_co)
            obj.data.update()

        self.print_time()
        return {"FINISHED"}

    def symmetrize(self, basis_co, shape_co, selected=None):
        """書き込み先の頂点インデックスと新しい座標を返す"""
        sign, axis_name = self.direction.split("_")
        axis = "XYZ".index(axis_name)
        side = basis_co[:, axis]
        is_source = side >= 0 if sign == "POSITIVE" else side <= 0
        if selected is not None:
            is_source &= selected

        mirror_indices = find_mirror_indices(basis_co, self.threshold, axis)
        src = np.flatnonzero(is_source & (mirror_indices != -1))
        dst = mirror_indices[src]
        delta = shape_co[src] - basis_co[src]
        delta[:, axis] *= -1
        return dst, basis_co[dst] + delta

    def lattice_symmetrize(self, obj):
        lattice = obj.data

        selected = [p.select for p in lattice.points]
        size_u = lattice.points_u
        size_v = lattice.points_v
        size_w = lattice.points_w

        axis = self.direction.split("_")[1]
        is_positive = self.direction.startswith("POSITIVE")

        for i in range(len(lattice.points)):
            if not selected[i]:
                continue

            mirror_i = self.find_mirror_point(i, axis, size_u, size_v, size_w)

            if axis == "X":
                pos = i % size_u
                mid = size_u / 2
            elif axis == "Y":
                pos = (i // size_u) % size_v
                mid = size_v / 2
            else:
                pos = i // (size_u * size_v)
                mid = size_w / 2

            is_positive_side = pos >= mid

            if (is_positive_side and is_positive) or (not is_positive_side and not is_positive):
                source_i = i
                target_i = mirror_i
            else:
                source_i = mirror_i
                target_i = i

            source_deform = lattice.points[source_i].co_deform.copy()
            target = lattice.points[target_i]
            target.co_deform = source_deform.copy()
            if axis == "X":
                target.co_deform.x = -source_deform.x
            elif axis == "Y":
                target.co_deform.y = -source_deform.y
            else:
                target.co_deform.z = -source_deform.z

    def find_mirror_point(self, index, axis, size_u, size_v, size_w):
        if axis == "X":
            u = index % size_u
            mirror_u = size_u - 1 - u
            return index - u + mirror_u
        elif axis == "Y":
            v = (index // size_u) % size_v
            mirror_v = size_v - 1 - v
            return index - (v * size_u) + (mirror_v * size_u)
        else:
            w = index // (size_u * size_v)
            mirror_w = size_w - 1 - w
            return index - (w * size_u * size_v) + (mirror_w * size_u * size_v)

def register():
    bpy.utils.register_class(MESH_OT_mio3sk_symmetrize)


def unregister():
    bpy.utils.unregister_class(MESH_OT_mio3sk_symmetrize)

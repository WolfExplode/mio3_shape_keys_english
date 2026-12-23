import bpy
import bmesh
import numpy as np
from bpy.props import BoolProperty, FloatProperty
from bpy.app.translations import pgettext_iface as tt_iface, pgettext_rpt
from ..utils.utils import is_local_obj, valid_shape_key
from ..classes.operator import Mio3SKOperator
from ..utils.mesh import NearestPoints, read_bmesh_co, set_bmesh_selection


class MESH_OT_mio3sk_select_moved(Mio3SKOperator):
    bl_idname = "mesh.mio3sk_select_moved"
    bl_label = "Select Moved by Shape Keys"
    bl_description = "Select vertices moved by shape keys"
    bl_options = {"REGISTER", "UNDO"}

    threshold: FloatProperty(
        name="Threshold",
        description="Minimum distance to consider as moved",
        default=0.0001,
        min=0.0,
        step=0.01,
        precision=4,
    )
    invert: BoolProperty(name="Invert", default=False)
    add: BoolProperty(name="Add", default=False)

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj) and obj.mode == "EDIT"

    def invoke(self, context, event):
        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            self.report({"WARNING"}, pgettext_rpt("Has not Shape Keys"))
            return {"CANCELLED"}

        basis_kb = obj.data.shape_keys.reference_key
        active_kb = obj.active_shape_key
        if basis_kb == active_kb:
            return {"CANCELLED"}
        
        if event.shift:
            self.add = True

        return self.execute(context)

    def execute(self, context):
        self.start_time()

        obj = context.active_object
        active_key = obj.active_shape_key
        basis_kb = obj.data.shape_keys.reference_key
        context.tool_settings.mesh_select_mode = (True, False, False)

        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.ensure_lookup_table()

        basis_layer = bm.verts.layers.shape.get(basis_kb.name)
        active_layer = bm.verts.layers.shape.get(active_key.name)

        delta = np.linalg.norm(read_bmesh_co(bm, basis_layer) - read_bmesh_co(bm, active_layer), axis=1)
        selected = delta > self.threshold
        if self.invert:
            selected = ~selected
        elif self.add:
            selected |= np.array([v.select for v in bm.verts], dtype=bool)
        set_bmesh_selection(bm, selected)

        bm.select_flush_mode()
        bmesh.update_edit_mesh(obj.data)
        self.print_time()
        return {"FINISHED"}


class MESH_OT_mio3sk_select_asymmetry(Mio3SKOperator):
    bl_idname = "mesh.mio3sk_select_asymmetry"
    bl_label = "Select Asymmetric Vertices"
    bl_description = "Select vertices that are asymmetric for the active shape key"
    bl_options = {"REGISTER", "UNDO"}

    threshold: FloatProperty(
        name="Threshold",
        default=0.0001,
        min=0.0,
        step=0.01,
        precision=4,
    )
    include_basis: BoolProperty(
        name="Include asymmetric vertices in Basis",
        description="Include vertices asymmetric at Basis",
        default=False,
    )

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj) and obj.mode == "EDIT"

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        active_key = obj.active_shape_key
        basis_kb = obj.data.shape_keys.reference_key
        context.tool_settings.mesh_select_mode = (True, False, False)

        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.ensure_lookup_table()

        basis_layer = bm.verts.layers.shape.get(basis_kb.name)
        active_layer = bm.verts.layers.shape.get(active_key.name)
        if basis_layer is None or active_layer is None:
            self.report(
                {"WARNING"},
                pgettext_rpt(
                    "Shape key layers missing in edit mesh; try toggling edit mode or updating shape keys"
                ),
            )
            return {"CANCELLED"}
        threshold_squared = self.threshold * self.threshold

        basis_co = read_bmesh_co(bm, basis_layer).astype(np.float64)
        active_co = read_bmesh_co(bm, active_layer).astype(np.float64)
        flip_x = np.array((-1.0, 1.0, 1.0))

        mirrored_co = basis_co * flip_x
        nearest, _ = NearestPoints(basis_co).find(mirrored_co)
        has_pair = ((mirrored_co - basis_co[nearest]) ** 2).sum(axis=1) <= threshold_squared

        # 先に見つかったペアを優先する
        pairs = np.full(len(basis_co), -1, dtype=np.int32)
        basis_asymmetric = []
        for i, (pair_idx, is_pair) in enumerate(zip(nearest.tolist(), has_pair.tolist())):
            if pairs[i] != -1:
                continue
            if is_pair:
                pairs[i] = pair_idx
                pairs[pair_idx] = i
            else:
                basis_asymmetric.append(i)

        selected = np.zeros(len(basis_co), dtype=bool)
        if self.include_basis:
            selected[basis_asymmetric] = True

        verts = np.flatnonzero(pairs != -1)
        mirror_verts = pairs[verts]
        difference = active_co[verts] - active_co[mirror_verts] * flip_x
        moved = (difference**2).sum(axis=1) > threshold_squared
        selected[verts[moved]] = True
        selected[mirror_verts[moved]] = True
        set_bmesh_selection(bm, selected)

        bm.select_flush_mode()
        bmesh.update_edit_mesh(obj.data)
        self.print_time()
        return {"FINISHED"}


classes = [MESH_OT_mio3sk_select_moved, MESH_OT_mio3sk_select_asymmetry]


def add_custom_menu_item(self, context):
    self.layout.separator()
    self.layout.operator(
        "mesh.mio3sk_select_moved",
        text=tt_iface("Moved by Shape Keys"),
    )


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_select_edit_mesh.append(add_custom_menu_item)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    bpy.types.VIEW3D_MT_select_edit_mesh.remove(add_custom_menu_item)

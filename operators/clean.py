import bpy
import bmesh
import numpy as np
from bpy.props import BoolProperty, FloatProperty, EnumProperty
from bpy.app.translations import pgettext_rpt
from ..classes.operator import Mio3SKOperator
from ..utils.utils import is_local_obj, valid_shape_key
from ..utils.mesh import read_bmesh_co, read_key_co, write_key_co


class MESH_OT_mio3sk_clean(Mio3SKOperator):
    bl_idname = "mesh.mio3sk_clean"
    bl_label = "Clean Vertex"
    bl_description = "Reset vertices that have not moved beyond threshold"
    bl_options = {"REGISTER", "UNDO"}

    selected_keys: BoolProperty(name="Selected All Keys", default=False, options={"SKIP_SAVE"})
    threshold: FloatProperty(
        name="Threshold",
        default=0.0001,
        min=0.0,
        step=0.01,
        precision=4,
    )

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj) and obj.mode == "EDIT"

    def invoke(self, context, event):
        obj = context.active_object
        if not is_local_obj(obj):
            return {"CANCELLED"}
        return self.execute(context)

    def draw(self, context):
        layout = self.layout
        layout.use_property_decorate = False
        layout.use_property_split = True
        layout.prop(self, "threshold")

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        if not valid_shape_key(obj):
            return {"CANCELLED"}
        
        obj.update_from_editmode()

        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.ensure_lookup_table()

        basis_co = read_key_co(obj.data.shape_keys.reference_key)
        distances = np.linalg.norm(read_bmesh_co(bm).astype(np.float64) - basis_co, axis=1)
        indices = np.flatnonzero((distances > 0) & (distances <= self.threshold))
        cleaned_count = len(indices)

        verts = bm.verts
        for i, co in zip(indices.tolist(), basis_co[indices].tolist()):
            verts[i].co = co

        bmesh.update_edit_mesh(obj.data)

        if cleaned_count > 0:
            self.report({"INFO"}, pgettext_rpt("Cleaned {} vertices").format(cleaned_count))

        self.print_time()
        return {"FINISHED"}


class OBJECT_OT_mio3sk_clean_selected(Mio3SKOperator):
    bl_idname = "object.mio3sk_clean_selected"
    bl_label = "Clean selected keys"
    bl_description = "Reset vertices that have not moved beyond threshold"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(
        name="Target",
        items=[
            ("ACTIVE", "Active Shape Key", ""),
            ("SELECTED", "Selected Shape Keys", ""),
            ("ALL", "All Shape Keys", ""),
        ],
        # options={"SKIP_SAVE"},
    )
    threshold: FloatProperty(
        name="Threshold",
        default=0.0001,
        min=0.0,
        step=0.01,
        precision=4,
    )

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj) and obj.mode == "OBJECT"

    def invoke(self, context, event):
        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self)

    # def draw(self, context):
    #     obj = context.active_object
    #     layout = self.layout
    #     selected_len = sum(ext.select for ext in obj.mio3sk.ext_data)
    #     key_blocks_len = len(obj.data.shape_keys.key_blocks) - 1
    #     if selected_len:
    #         layout.label(
    #             text=tt_iface("{1} of {0} shape keys selected").format(key_blocks_len, selected_len),
    #             icon="SHAPEKEY_DATA",
    #         )
    #     layout.prop(self, "threshold")

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}

        basis_kb = obj.data.shape_keys.reference_key
        key_blocks = obj.data.shape_keys.key_blocks

        if self.mode == "ACTIVE":
            selected_names = {obj.active_shape_key.name}
        elif self.mode == "SELECTED":
            selected_names = {ext.name for ext in obj.mio3sk.ext_data if ext.select}
        else:
            selected_names = {kb.name for kb in key_blocks[1:]}

        basis_co = read_key_co(basis_kb)
        threshold = self.threshold
        for kb in key_blocks[1:]:
            if kb.name not in selected_names or kb == basis_kb:
                continue

            shape_co = read_key_co(kb)
            dist = np.linalg.norm(shape_co - basis_co, axis=1)
            small_movement_mask = (dist > 0) & (dist <= threshold)
            if small_movement_mask.any():
                shape_co[small_movement_mask] = basis_co[small_movement_mask]
                write_key_co(kb, shape_co)

        obj.data.update()
        self.print_time()
        return {"FINISHED"}


classes = [MESH_OT_mio3sk_clean, OBJECT_OT_mio3sk_clean_selected]


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

import bpy
import numpy as np
from bpy.props import BoolProperty
from ..classes.operator import Mio3SKOperator
from ..utils.utils import is_local_obj, valid_shape_key
from ..utils.mesh import add_mirror_selection, read_key_co, write_key_co, write_shape_co


class OBJECT_OT_mio3sk_switch_with_basis(Mio3SKOperator):
    bl_idname = "object.mio3sk_switch_with_basis"
    bl_label = "Switch to Basis"
    bl_description = "Swap active shape key with basis shape"
    bl_options = {"REGISTER", "UNDO"}

    selected: BoolProperty(
        name="Selected",
        options={"SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj)

    def invoke(self, context, event):
        obj = context.active_object
        if obj.mode == "OBJECT" and event.alt:
            self.selected = True
        return self.execute(context)

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}

        obj.update_from_editmode()

        is_edit = obj.mode == "EDIT"
        key_blocks = obj.data.shape_keys.key_blocks

        if obj.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        if self.selected:
            selected_names = {ext.name for ext in obj.mio3sk.ext_data if ext.select}
            target_key_blocks = [kb for kb in key_blocks if kb.name in selected_names]
        else:
            target_key_blocks = [obj.active_shape_key]

        basis_kb = obj.data.shape_keys.reference_key
        for kb in target_key_blocks:
            basis_co = read_key_co(basis_kb)
            shape_co = read_key_co(kb)

            if is_edit:
                selected = np.empty(len(basis_co), dtype=bool)
                obj.data.vertices.foreach_get("select", selected)
                if obj.use_mesh_mirror_x:
                    add_mirror_selection(basis_co, selected)
                new_basis_co = np.where(selected[:, None], shape_co, basis_co)
                new_shape_co = np.where(selected[:, None], basis_co, shape_co)
            else:
                new_basis_co, new_shape_co = shape_co, basis_co

            write_shape_co(obj, basis_kb, new_basis_co)
            write_key_co(kb, new_shape_co)

        if is_edit:
            bpy.ops.object.mode_set(mode="EDIT")

        obj.data.update()
        self.print_time()
        return {"FINISHED"}


def register():
    bpy.utils.register_class(OBJECT_OT_mio3sk_switch_with_basis)


def unregister():
    bpy.utils.unregister_class(OBJECT_OT_mio3sk_switch_with_basis)

import bpy
import numpy as np
from bpy.props import BoolProperty
from ..classes.operator import Mio3SKOperator
from ..utils.utils import valid_shape_key, is_local_obj
from ..utils.mesh import read_key_co, write_key_co, write_shape_co


class OBJECT_OT_mio3sk_apply_to_basis(Mio3SKOperator):
    bl_idname = "object.mio3sk_apply_to_basis"
    bl_label = "Apply to Basis"
    bl_description = "Apply to Basis"
    bl_options = {"REGISTER", "UNDO"}

    use_protect_delta: BoolProperty(
        name="Enable expression protection",
        description="Prevent affecting keys like 'blink' that have expression protection set",
    )

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj)

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "use_protect_delta")

    def invoke(self, context, event):
        obj = context.active_object
        use_protect_delta = any(ext for ext in obj.mio3sk.ext_data if ext.protect_delta)
        if use_protect_delta:
            return context.window_manager.invoke_props_dialog(self)
        else:
            return self.execute(context)

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}

        obj.update_from_editmode()

        is_edit = obj.mode == "EDIT"
        shape_keys = obj.data.shape_keys
        basis_kb = shape_keys.reference_key
        active_kb = obj.active_shape_key
        active_kb_index = obj.active_shape_key_index

        if is_edit:
            obj.active_shape_key_index = 0
            bpy.ops.mesh.blend_from_shape(shape=active_kb.name, add=False)
            obj.active_shape_key_index = active_kb_index
        else:
            write_shape_co(obj, basis_kb, read_key_co(active_kb))

        obj.data.update()

        context.window_manager.mio3sk.apply_to_basis = active_kb.name

        if self.use_protect_delta:
            if is_edit:
                bpy.ops.object.mode_set(mode="OBJECT")

            bas_co = read_key_co(basis_kb)
            delta_co = read_key_co(active_kb) - bas_co

            for ext in obj.mio3sk.ext_data:
                if ext.protect_delta and (target_kb := shape_keys.key_blocks.get(ext.name)) is not None:
                    target_co = read_key_co(target_kb)
                    moved = np.any(np.abs(target_co - bas_co) > 1e-6, axis=1)
                    if moved.any():
                        target_co[moved] -= delta_co[moved]
                        write_key_co(target_kb, target_co)

            obj.data.update()

            if is_edit:
                bpy.ops.object.mode_set(mode="EDIT")

        self.print_time()
        return {"FINISHED"}


classes = [
    OBJECT_OT_mio3sk_apply_to_basis,
]


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

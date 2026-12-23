import bpy
import numpy as np
from ..classes.operator import Mio3SKOperator
from ..utils.mesh import read_key_co, write_key_co
from ..utils.utils import valid_shape_key
from .blend import vertex_group_weights


class OBJECT_OT_mio3sk_apply_mask(Mio3SKOperator):
    bl_idname = "object.mio3sk_apply_mask"
    bl_label = "Apply Mask"
    bl_description = "Apply Mask"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj) and obj.mode == "OBJECT"

    def execute(self, context):
        self.start_time()

        obj = context.active_object
        active_kb = obj.active_shape_key
        weights = vertex_group_weights(obj, active_kb.vertex_group)
        if weights is None:
            return {"CANCELLED"}

        relative_co = read_key_co(active_kb.relative_key)
        delta = read_key_co(active_kb) - relative_co
        write_key_co(active_kb, relative_co + delta * weights[:, np.newaxis])
        active_kb.vertex_group = ""
        obj.data.update()

        self.print_time()
        return {"FINISHED"}


classes = [
    OBJECT_OT_mio3sk_apply_mask,
]


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

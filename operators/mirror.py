import bpy
from ..classes.operator import Mio3SKOperator
from ..utils.utils import is_local_obj, valid_shape_key
from ..utils.mesh import find_mirror_indices, mirror_shape, read_key_co, write_key_co


class MESH_OT_mio3sk_mirror(Mio3SKOperator):
    bl_idname = "mesh.mio3sk_mirror"
    bl_label = "Mirror active key left/right"
    bl_description = "Mirror active shape key on X axis"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj) and obj.mode == "OBJECT"

    def invoke(self, context, event):
        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}
        return self.execute(context)

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}
        
        basis_kb = obj.data.shape_keys.reference_key
        target_kb = obj.active_shape_key
        if not target_kb or target_kb == basis_kb:
            return {"CANCELLED"}

        basis_co = read_key_co(basis_kb)
        result_co = mirror_shape(basis_co, read_key_co(target_kb), find_mirror_indices(basis_co))
        write_key_co(target_kb, result_co)
        obj.data.update()

        self.print_time()
        return {"FINISHED"}


def register():
    bpy.utils.register_class(MESH_OT_mio3sk_mirror)


def unregister():
    bpy.utils.unregister_class(MESH_OT_mio3sk_mirror)

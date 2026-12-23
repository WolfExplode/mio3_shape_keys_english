import bpy
from ..classes.operator import Mio3SKOperator
from ..utils.utils import is_local_obj, valid_shape_key
from ..utils.mesh import read_key_co, write_key_co


class OBJECT_OT_mio3sk_invert(Mio3SKOperator):
    bl_idname = "mesh.mio3sk_invert"
    bl_label = "Invert shape"
    bl_description = "Invert shape key delta"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj)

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

        active_kb = obj.active_shape_key
        basis_kb = obj.data.shape_keys.reference_key

        if active_kb == basis_kb:
            return {"CANCELLED"}

        if obj.mode == "OBJECT":
            basis_co = read_key_co(basis_kb)
            write_key_co(active_kb, basis_co - (read_key_co(active_kb) - basis_co))
            obj.data.update()
        else:
            try:
                bpy.ops.mesh.blend_from_shape(shape=basis_kb.name, blend=2, add=False)
            except Exception as e:
                self.report({"ERROR"}, str(e))

        self.print_time()
        return {"FINISHED"}


def register():
    bpy.utils.register_class(OBJECT_OT_mio3sk_invert)


def unregister():
    bpy.utils.unregister_class(OBJECT_OT_mio3sk_invert)

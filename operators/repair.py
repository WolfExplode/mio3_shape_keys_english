import bpy
import numpy as np
from bpy.types import ShapeKey
from bpy.props import BoolProperty, FloatProperty, StringProperty
from ..classes.operator import Mio3SKOperator
from ..utils.mesh import read_key_co, write_key_co


class MESH_OT_mio3sk_repair(Mio3SKOperator):
    bl_idname = "mesh.mio3sk_repair"
    bl_label = "Repair shape keys"
    bl_description = "Repair broken shape keys by applying to Basis (source key must exist)"
    bl_options = {"REGISTER", "UNDO"}

    source: StringProperty(name="Shape")
    blend: FloatProperty(name="Blend", default=-1, min=-2, max=2, step=10)
    moved_only: BoolProperty(name="Moved vertices only", default=True)

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and context.window_manager.mio3sk.apply_to_basis and obj.mode == "OBJECT"

    def invoke(self, context, event):
        self.source = context.window_manager.mio3sk.apply_to_basis
        return self.execute(context)

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        active_kb = obj.active_shape_key
        source_kb = obj.data.shape_keys.key_blocks.get(self.source)
        basis_kb = obj.data.shape_keys.reference_key
        if source_kb is None:
            return {"FINISHED"}

        self.repair(basis_kb, source_kb, active_kb, self.blend, self.moved_only)
        obj.data.update()

        self.print_time()
        return {"FINISHED"}

    @staticmethod
    def repair(basis_kb: ShapeKey, source_kb: ShapeKey, target_kb: ShapeKey, blend, moved_only):
        bas_co = read_key_co(basis_kb)
        act_co = read_key_co(target_kb)
        delta_co = read_key_co(source_kb) - bas_co

        if moved_only:
            moved = np.any(np.abs(act_co - bas_co) > 1e-6, axis=1)
            if moved.any():
                act_co[moved] += delta_co[moved] * blend
        else:
            act_co += delta_co * blend

        write_key_co(target_kb, act_co)

    def draw(self, context):
        obj = context.active_object
        key = obj.data.shape_keys
        layout = self.layout

        split = layout.split(factor=0.35)
        split.label(text="Shape")
        split.prop_search(self, "source", key, "key_blocks", text="")
        split = layout.split(factor=0.35)
        split.label(text="Blend")
        split.prop(self, "blend", text="")
        split = layout.split(factor=0.35)
        split.label(text="")
        row = split.row(align=True)
        row.prop(self, "moved_only", text="Vertices with movement only")


classes = [
    MESH_OT_mio3sk_repair,
]


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

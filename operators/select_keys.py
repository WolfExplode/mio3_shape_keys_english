from importlib import import_module

import addon_utils
import bpy
import numpy as np
from bpy.props import BoolProperty, FloatProperty, StringProperty
from bpy.app.translations import pgettext_rpt
from ..classes.operator import Mio3SKOperator
from ..utils.utils import is_local_obj, has_shape_key
from ..utils.mesh import NearestPoints, read_key_co
from ..utils.ext_data import check_update, refresh_filter_flag, refresh_ui_select, clear_filter


class MIO3SKSelectKeysBase(Mio3SKOperator):
    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH"

    def invoke(self, context, event):
        obj = context.active_object

        if not is_local_obj(obj):
            return {"CANCELLED"}

        if not has_shape_key(obj):
            self.report({"WARNING"}, pgettext_rpt("Has not Shape Keys"))
            return {"CANCELLED"}

        return self.execute(context)


class OBJECT_OT_mio3sk_select_all_unused(MIO3SKSelectKeysBase):
    bl_idname = "object.mio3sk_select_all_unused"
    bl_label = "Select unused keys"
    bl_description = "Select keys that are unused"
    bl_options = {"REGISTER", "UNDO"}

    threshold: FloatProperty(
        name="Threshold",
        default=0.00001,
        min=0.0,
        step=0.01,
        precision=6,
        # unit="LENGTH",
    )

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        key_blocks = obj.data.shape_keys.key_blocks
        basis_kb = obj.data.shape_keys.reference_key

        clear_filter(context, obj)

        basis_co = read_key_co(basis_kb)

        select_keys = set()
        for kb in key_blocks[1:]:
            if np.any(np.abs(basis_co - read_key_co(kb)) > self.threshold):
                continue
            select_keys.add(kb.name)

        for ext in obj.mio3sk.ext_data:
            ext["select"] = ext.name in select_keys

        refresh_filter_flag(context, obj)
        self.print_time()
        return {"FINISHED"}


class OBJECT_OT_mio3sk_select_all_by_verts(MIO3SKSelectKeysBase):
    bl_idname = "object.mio3sk_select_all_by_verts"
    bl_label = "Select keys using selected vertices"
    bl_description = "Select keys that move selected vertices"
    bl_options = {"REGISTER", "UNDO"}

    threshold: FloatProperty(
        name="Threshold",
        description="Minimum distance to consider as moved (cm)",
        default=0.0001,
        min=0.0,
        step=0.01,
        precision=4,
        # unit="LENGTH",
    )

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and obj.mode == "EDIT"

    def invoke(self, context, event):
        obj = context.active_object

        if not is_local_obj(obj):
            return {"CANCELLED"}

        if not has_shape_key(obj):
            self.report({"WARNING"}, pgettext_rpt("Has not Shape Keys"))
            return {"CANCELLED"}

        if not obj.data.total_vert_sel:
            self.report({"WARNING"}, pgettext_rpt("No vertices selected"))
            return {"CANCELLED"}

        return self.execute(context)

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        key_blocks = obj.data.shape_keys.key_blocks

        clear_filter(context, obj)

        obj.update_from_editmode()
        selected = np.empty(len(obj.data.vertices), dtype=bool)
        obj.data.vertices.foreach_get("select", selected)
        basis_co = read_key_co(obj.data.shape_keys.reference_key)[selected]

        select_keys = set()
        for kb in key_blocks[1:]:
            delta = np.linalg.norm(basis_co - read_key_co(kb)[selected], axis=1)
            if np.any(delta > self.threshold):
                select_keys.add(kb.name)

        for ext in obj.mio3sk.ext_data:
            ext["select"] = ext.name in select_keys

        refresh_filter_flag(context, obj)
        self.print_time()
        return {"FINISHED"}


class OBJECT_OT_mio3sk_select_all_asymmetry(MIO3SKSelectKeysBase):
    bl_idname = "object.mio3sk_select_all_asymmetry"
    bl_label = "Select asymmetric L/R keys"
    bl_description = "Select asymmetric shape keys"
    bl_options = {"REGISTER", "UNDO"}

    threshold: FloatProperty(
        name="Threshold",
        default=0.0001,
        min=0.0,
        step=0.01,
        precision=4,
        # unit="LENGTH",
    )

    exclude_asymmetry_names: BoolProperty(
        name="Exclude asymmetric key names", description="Exclude elements assumed asymmetric", default=True
    )
    exclude_hide: BoolProperty(
        name="Exclude hidden vertices", description="Check hidden vertices for asymmetry", default=False
    )
    exclude_suffix = [
        "_L", "_R", "_l", "_r", ".L", ".R", ".l", ".r", "-L", "-R", "-l", "-r",
        "Left", "Right", "left", "right", "左", "右", "ウィンク", "ウィンク２"
    ] # fmt: skip

    def draw(self, context):
        layout = self.layout
        split = layout.split(factor=0.3)
        split.label(text="")
        col = split.column()
        col.prop(self, "exclude_asymmetry_names")
        col.prop(self, "exclude_hide")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        key_blocks = obj.data.shape_keys.key_blocks
        basis_kb = obj.data.shape_keys.reference_key

        clear_filter(context, obj)

        v_len = len(obj.data.vertices)

        visible_verts = np.arange(v_len)
        if self.exclude_hide:
            hide = np.empty(v_len, dtype=bool)
            obj.data.vertices.foreach_get("hide", hide)
            visible_verts = np.flatnonzero(~hide)
            if len(visible_verts) == 0:
                return {"CANCELLED"}

        basis_co = read_key_co(basis_kb)

        threshold = self.threshold
        mirrored_co = basis_co[visible_verts]
        queries = mirrored_co.copy()
        mirrored_co[:, 0] *= -1
        found, distances = NearestPoints(mirrored_co).find(queries)
        is_paired = distances < threshold
        pair_indices = visible_verts[is_paired]
        valid_mirror_indices = visible_verts[found[is_paired]]

        suffix_set = set(self.exclude_suffix)
        candidate_keys = []
        if self.exclude_asymmetry_names:
            candidate_keys = [kb for kb in key_blocks[1:] if not any(kb.name.endswith(suffix) for suffix in suffix_set)]
        else:
            candidate_keys = key_blocks[1:]

        select_keys = set()
        for kb in candidate_keys:
            deformation = read_key_co(kb) - basis_co
            left_deform = deformation[pair_indices]
            right_deform = deformation[valid_mirror_indices]
            right_deform[:, 0] *= -1
            diff = np.abs(left_deform - right_deform)
            is_asymmetric = np.any(diff > threshold)
            if is_asymmetric:
                select_keys.add(kb.name)

        for ext in obj.mio3sk.ext_data:
            ext["select"] = ext.name in select_keys

        refresh_filter_flag(context, obj)
        obj.data.update()
        self.print_time()
        return {"FINISHED"}


def _load_shape_symmetry_check():
    try:
        module = import_module("Symmetrize_Plus.symmetry")
    except ModuleNotFoundError as exc:
        if exc.name not in {"Symmetrize_Plus", "Symmetrize_Plus.symmetry"}:
            raise
        for addon in addon_utils.modules():
            if addon.bl_info.get("name") == "Symmetrize Plus":
                module = import_module(f"{addon.__name__}.symmetry")
                break
        else:
            raise
    return module.find_mirror_pairs


def _find_asymmetric_shape_keys(shape_keys, find_mirror_pairs, threshold, *, excluded=()):
    basis = shape_keys.reference_key
    basis_coordinates = read_key_co(basis)
    pairs = find_mirror_pairs(basis_coordinates.tolist(), match_distance=threshold)
    if not pairs:
        return None

    if excluded:
        pairs = [(left, right) for left, right in pairs if left not in excluded and right not in excluded]
        if not pairs:
            return set()

    left, right = np.asarray(pairs, dtype=np.intp).T
    selected = set()
    for key in shape_keys.key_blocks:
        if key == basis:
            continue
        relative = key.relative_key if shape_keys.use_relative else basis
        reference = basis_coordinates
        if relative and relative != basis:
            reference = read_key_co(relative)

        coordinates = read_key_co(key)
        left_delta = coordinates[left] - reference[left]
        right_delta = coordinates[right] - reference[right]
        right_delta[:, 0] *= -1
        difference = left_delta - right_delta
        if np.any(np.einsum("ij,ij->i", difference, difference) > threshold * threshold):
            selected.add(key.name)
    return selected


class OBJECT_OT_mio3sk_select_asymmetric_shapes(MIO3SKSelectKeysBase):
    bl_idname = "object.mio3sk_select_asymmetric_shapes"
    bl_label = "Select Asymmetric Shape Keys"
    bl_description = "Select shape keys that deform mirrored Basis vertices asymmetrically across local X"
    bl_options = {"REGISTER", "UNDO"}

    threshold: FloatProperty(
        name="Threshold",
        description="Maximum mirror-pair distance and tolerated deformation difference in local units",
        default=0.001,
        min=1e-8,
        precision=5,
        subtype="DISTANCE",
    )
    exclude_vertex_group: StringProperty(
        name="Exclude Vertex Group",
        description="Skip mirror pairs that include a vertex assigned to this group, including zero-weight assignments",
    )

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return (
            super().poll(context)
            and obj.mode in {"OBJECT", "EDIT"}
            and has_shape_key(obj)
        )

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "threshold")
        obj = context.active_object
        if obj.vertex_groups:
            layout.prop_search(self, "exclude_vertex_group", obj, "vertex_groups", text="Exclude Vertex Group")

    def invoke(self, context, event):
        obj = context.active_object
        if is_local_obj(obj) and obj.vertex_groups:
            return context.window_manager.invoke_props_dialog(self)
        return super().invoke(context, event)

    def execute(self, context):
        obj = context.active_object
        if not is_local_obj(obj):
            return {"CANCELLED"}

        try:
            find_mirror_pairs = _load_shape_symmetry_check()
        except (ImportError, AttributeError):
            self.report({"WARNING"}, "Install or update Symmetrize Plus to use this command")
            return {"CANCELLED"}

        self.start_time()
        if obj.mode == "EDIT":
            obj.update_from_editmode()

        excluded = set()
        group = obj.vertex_groups.get(self.exclude_vertex_group)
        if group is not None:
            group_index = group.index
            excluded = {
                vertex.index
                for vertex in obj.data.vertices
                if any(weight.group == group_index for weight in vertex.groups)
            }

        select_keys = _find_asymmetric_shape_keys(
            obj.data.shape_keys, find_mirror_pairs, self.threshold, excluded=excluded
        )
        if select_keys is None:
            self.report({"WARNING"}, "No mirrored vertex pairs found in the Basis at this threshold")
            return {"CANCELLED"}

        check_update(context, obj)
        clear_filter(context, obj)
        for ext in obj.mio3sk.ext_data:
            ext["select"] = ext.name in select_keys
        refresh_filter_flag(context, obj)
        self.print_time()
        return {"FINISHED"}


class OBJECT_OT_mio3sk_select_all(MIO3SKSelectKeysBase):
    bl_idname = "object.mio3sk_select_all"
    bl_label = "Select All"
    bl_description = "Select all shape keys"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    all: BoolProperty(name="All", default=False, options={"SKIP_SAVE"})

    def invoke(self, context, event):
        if event.shift:
            self.all = True
        return self.execute(context)

    def execute(self, context):
        obj = context.active_object
        basis_kb = obj.data.shape_keys.reference_key
        for ext in obj.mio3sk.ext_data:
            if (self.all or not ext.filter_flag) and ext.name != basis_kb.name:
                ext["select"] = True
            else:
                ext["select"] = False
        refresh_filter_flag(context, obj)
        return {"FINISHED"}


class OBJECT_OT_mio3sk_deselect_all(MIO3SKSelectKeysBase):
    bl_idname = "object.mio3sk_deselect_all"
    bl_label = "Deselect All"
    bl_description = "Deselect all shape keys"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def execute(self, context):
        obj = context.active_object
        for ext in obj.mio3sk.ext_data:
            ext["select"] = False
        refresh_filter_flag(context, obj)
        return {"FINISHED"}


class OBJECT_OT_mio3sk_select_group_toggle(MIO3SKSelectKeysBase):
    bl_idname = "object.mio3sk_select_group_toggle"
    bl_label = "Select or deselect all in group"
    bl_description = "Select or deselect all group shape keys"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    key: StringProperty(name="Key")
    alt: BoolProperty(name="Alt", default=False, options={"SKIP_SAVE"})

    def invoke(self, context, event):
        self.alt = event.alt
        return self.execute(context)

    def execute(self, context):
        obj = context.active_object
        prop_o = obj.mio3sk
        if not has_shape_key(obj):
            return {"CANCELLED"}

        active_ext = prop_o.ext_data.get(self.key)
        if active_ext.is_group and self.alt:
            prop_o = obj.mio3sk
            current = False
            for kb in obj.data.shape_keys.key_blocks:
                ext = prop_o.ext_data.get(kb.name)
                if kb.name == active_ext.name:
                    current = True
                elif current and ext.is_group:
                    break
                elif current:
                    cext = prop_o.ext_data.get(kb.name)
                    cext["select"] = active_ext.select

        refresh_ui_select(obj)
        return {"FINISHED"}


class OBJECT_OT_mio3sk_select_all_error(MIO3SKSelectKeysBase):
    bl_idname = "object.mio3sk_select_all_error"
    bl_label = "Select error keys"
    bl_description = "Select shape keys that cause errors when applying modifier (Basis vertex count differs)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        self.start_time()
        obj = context.active_object
        show_only_shape_key = obj.show_only_shape_key
        obj.show_only_shape_key = False

        clear_filter(context, obj)

        key_blocks = obj.data.shape_keys.key_blocks
        values = [0.0] * len(key_blocks)
        mutes = [False] * len(key_blocks)
        key_blocks.foreach_get("value", values)
        key_blocks.foreach_get("mute", mutes)
        key_blocks.foreach_set("value", [0.0] * len(key_blocks))
        key_blocks.foreach_set("mute", [False] * len(key_blocks))

        depsgraph = context.evaluated_depsgraph_get()
        base_vcount = len(obj.evaluated_get(depsgraph).data.vertices)

        select_keys = set()
        for kb in key_blocks[1:]:
            kb.value = 1.0
            depsgraph.update()
            if base_vcount != len(obj.evaluated_get(depsgraph).data.vertices):
                select_keys.add(kb.name)
            kb.value = 0.0

        key_blocks.foreach_set("value", values)
        key_blocks.foreach_set("mute", mutes)

        for ext in obj.mio3sk.ext_data:
            ext["select"] = ext.name in select_keys

        obj.show_only_shape_key = show_only_shape_key
        refresh_filter_flag(context, obj)
        self.print_time()
        return {"FINISHED"}


class OBJECT_OT_mio3sk_select_invert(MIO3SKSelectKeysBase):
    bl_idname = "object.mio3sk_select_invert"
    bl_label = "Invert selection"
    bl_description = "Invert shape key selection"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        basis_kb = obj.data.shape_keys.reference_key
        for ext in obj.mio3sk.ext_data:
            if ext.name == basis_kb.name:
                continue
            ext["select"] = not ext.select
        refresh_filter_flag(context, obj)
        return {"FINISHED"}


classes = [
    OBJECT_OT_mio3sk_select_all_unused,
    OBJECT_OT_mio3sk_select_all_by_verts,
    OBJECT_OT_mio3sk_select_all_asymmetry,
    OBJECT_OT_mio3sk_select_asymmetric_shapes,
    OBJECT_OT_mio3sk_select_all,
    OBJECT_OT_mio3sk_deselect_all,
    OBJECT_OT_mio3sk_select_group_toggle,
    OBJECT_OT_mio3sk_select_all_error,
    OBJECT_OT_mio3sk_select_invert,
]


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

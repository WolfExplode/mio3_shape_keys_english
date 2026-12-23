import re
import bpy
import numpy as np
import gpu
from mathutils import Vector
from bpy.types import Object, ShapeKey, SpaceView3D
from bpy.props import BoolProperty, FloatProperty, EnumProperty
from bpy.app.translations import pgettext_iface as tt_iface
from bpy.app.translations import pgettext_rpt
from gpu_extras.batch import batch_for_shader
from ..classes.operator import Mio3SKOperator
from ..utils.utils import is_local_obj, has_shape_key, valid_shape_key, move_shape_key_below, move_shape_key_to, reorder_shape_keys, get_index_below
from ..utils.mesh import find_mirror_indices, mirror_shape, read_key_co, write_key_co
from ..utils.ext_data import refresh_data, add_ext_data, copy_ext_info, create_composer_rule
from ..utils.mirror import get_mirror_name, parse_side_name


class OBJECT_OT_mio3sk_duplicate(Mio3SKOperator):
    bl_idname = "object.mio3sk_duplicate"
    bl_label = "Duplicate Shape Key"
    bl_description = "Duplicate Shape Key"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and has_shape_key(obj) and obj.mode == "OBJECT"

    @staticmethod
    def get_unique_copy_name(existing_names, base_name):
        if base_name not in existing_names:
            return base_name
        counter = 2
        while True:
            new_name = "{} {}".format(base_name, str(counter))
            if new_name not in existing_names:
                return new_name
            counter += 1

    def execute(self, context):
        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}

        key_blocks = obj.data.shape_keys.key_blocks
        active_kb = obj.active_shape_key
        move_idx = len(key_blocks)

        new_kb = obj.shape_key_add(name="__tmp__", from_mix=False)
        new_kb.value = 0.0  # 5.0 以降は 1.0 で追加される
        new_kb.slider_max = 10.0
        new_kb.slider_min = active_kb.slider_min
        new_kb.slider_max = active_kb.slider_max
        new_kb.vertex_group = active_kb.vertex_group
        new_kb.relative_key = active_kb.relative_key

        obj.active_shape_key_index = len(key_blocks) - 1

        match = re.search(r" copy( \d+)?$", active_kb.name)
        if match:
            base_name = active_kb.name[: match.start()] + " copy"
            new_kb.name = self.get_unique_copy_name(key_blocks.keys(), base_name)
        else:
            base_name = "{} copy".format(active_kb.name)
            new_kb.name = self.get_unique_copy_name(key_blocks.keys(), base_name)

        write_key_co(new_kb, read_key_co(active_kb))

        refresh_data(context, obj, check=True)
        move_shape_key_below(obj, key_blocks.find(active_kb.name), move_idx)

        active_ext = obj.mio3sk.ext_data.get(active_kb.name)
        new_ext = obj.mio3sk.ext_data.get(new_kb.name)
        if active_ext and new_ext:
            new_ext["select"] = active_ext.select
            copy_ext_info(active_ext, new_ext)

        refresh_data(context, obj, check=True, group=True, filter=True)
        return {"FINISHED"}


class OBJECT_OT_mio3sk_generate_lr(Mio3SKOperator):
    bl_idname = "object.mio3sk_generate_lr"
    bl_label = "Split L/R Shape Keys"
    bl_description = "Generate L/R shape keys from active key"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(
        name="Source",
        items=[("ACTIVE", "Active Shape Key", ""), ("SELECTED", "Selected Shape Keys", "")],
        options={"SKIP_SAVE"},
    )
    setup_rules: BoolProperty(
        name="Create shape sync rule",
        description="Create rules for continuous sync with source data",
        default=True,
        options={"SKIP_SAVE"},
    )
    remove_source: BoolProperty(name="Remove source shape key", options={"SKIP_SAVE"})
    smoothing_radius: FloatProperty(
        name="Smoothing radius",
        default=0,
        min=0.0,
        step=0.1,
        precision=3,
    )

    _guide_draw_handle = None
    _guide_bbox_yz = None

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj) and obj.mode == "OBJECT"

    def invoke(self, context, event):
        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}

        self._add_guide(context)

        selected_names = {ext.name for ext in obj.mio3sk.ext_data if ext.select}
        if selected_names and obj.active_shape_key.name in selected_names:
            self.mode = "SELECTED"
        return context.window_manager.invoke_props_dialog(self)

    def cancel(self, context):
        self._remove_guide(context)

    def _tag_view3d_redraw(self, context):
        for area in context.window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()

    def _draw_guide(self, context):
        if self._guide_bbox_yz is None:
            return

        obj = context.active_object
        min_y, max_y, min_z, max_z = self._guide_bbox_yz

        radius = self.smoothing_radius
        matrix_world = obj.matrix_world
        xs = [0.0]
        if radius > 0.0:
            xs.extend([-radius, radius])

        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        shader.bind()

        for x in xs:
            p0 = matrix_world @ Vector((x, min_y, min_z))
            p1 = matrix_world @ Vector((x, min_y, max_z))
            p2 = matrix_world @ Vector((x, max_y, max_z))
            p3 = matrix_world @ Vector((x, max_y, min_z))

            coords = (p0, p1, p1, p2, p2, p3, p3, p0)
            batch = batch_for_shader(shader, "LINES", {"pos": coords})

            gpu.state.line_width_set(2.0 if x == 0.0 else 1.0)

            shader.uniform_float("color", (1.00, 0.40, 0.66, 1.0))
            batch.draw(shader)

        gpu.state.line_width_set(1.0)

    def _add_guide(self, context):
        if self._guide_draw_handle is None:
            self._guide_draw_handle = SpaceView3D.draw_handler_add(
                self._draw_guide, (context,), "WINDOW", "POST_VIEW"
            )
            self._tag_view3d_redraw(context)

            bb = context.active_object.bound_box
            ys = [v[1] for v in bb]
            zs = [v[2] for v in bb]
            self._guide_bbox_yz = (min(ys), max(ys), min(zs), max(zs))

    def _remove_guide(self, context):
        if self._guide_draw_handle is not None:
            SpaceView3D.draw_handler_remove(self._guide_draw_handle, "WINDOW")
            self._guide_draw_handle = None
            self._guide_bbox_yz = None
            self._tag_view3d_redraw(context)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        obj = context.active_object
        selected_len = sum(ext.select for ext in obj.mio3sk.ext_data)
        key_blocks_len = len(obj.data.shape_keys.key_blocks) - 1
        if selected_len:
            layout.label(
                text=tt_iface("{1} of {0} shape keys selected").format(key_blocks_len, selected_len),
                icon="SHAPEKEY_DATA",
            )
        col = layout.column(heading="Mode")
        col.prop(self, "mode", expand=True)
        col = layout.column()
        col.prop(self, "setup_rules")
        col.prop(self, "remove_source")
        col.prop(self, "smoothing_radius")

    def execute(self, context):
        self.start_time()

        self._remove_guide(context)

        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}

        active_kb = obj.active_shape_key
        key_blocks = obj.data.shape_keys.key_blocks
        key_names = key_blocks.keys()
        before_len = len(key_names)

        basis_name = obj.data.shape_keys.reference_key.name
        selected_names = [name for name in self.get_selected_names(obj, self.mode, sort=True) if name != basis_name]
        if not selected_names:
            return {"CANCELLED"}

        for name in selected_names:
            new_kb_l, new_kb_r = self.create_shape_key(context, obj, key_blocks, name)
            if new_kb_l is None or new_kb_r is None:
                continue

            key_names.insert(key_names.index(name) + 1, new_kb_l.name)
            key_names.insert(key_names.index(name) + 2, new_kb_r.name)

        if len(key_names) != before_len:
            reorder_shape_keys(obj, key_names[key_names.index(selected_names[0]) :])

        if self.remove_source:
            if self.mode == "ACTIVE":
                idx = key_blocks.find(active_kb.name)
                obj.shape_key_remove(active_kb)
                obj.active_shape_key_index = idx
            else:
                for name in selected_names:
                    if kb := key_blocks.get(name):
                        obj.shape_key_remove(kb)
                obj.active_shape_key_index = len(key_blocks) - 1
        else:
            obj.active_shape_key_index = key_blocks.find(active_kb.name)

        refresh_data(context, obj, check=True, group=True, filter=True)
        self.print_time()
        return {"FINISHED"}

    def create_shape_key(self, context, obj: Object, key_blocks, name):
        prop_o = obj.mio3sk
        active_kb: ShapeKey = key_blocks[name]
        active_ext = prop_o.ext_data.get(active_kb.name)

        new_kb_l = obj.shape_key_add(name="{}{}".format(active_kb.name, "_L"), from_mix=False)
        new_kb_r = obj.shape_key_add(name="{}{}".format(active_kb.name, "_R"), from_mix=False)

        new_kb_l.value = new_kb_r.value = 0.0  # 5.0 以降は 1.0 で追加される

        basis_co = read_key_co(obj.data.shape_keys.reference_key)
        deform = read_key_co(active_kb) - basis_co
        radius = self.smoothing_radius
        x = basis_co[:, 0]
        if radius <= 0.0:
            is_pos = x > np.float32(0.0)
            is_neg = x < np.float32(0.0)
            is_center = ~(is_pos | is_neg)
            weight_l = is_pos.astype(np.float32) + is_center.astype(np.float32) * np.float32(0.5)
            weight_r = is_neg.astype(np.float32) + is_center.astype(np.float32) * np.float32(0.5)
        else:
            radius_f = np.float32(radius)
            t = (x + radius_f) / (np.float32(2.0) * radius_f)
            t = np.clip(t, np.float32(0.0), np.float32(1.0))
            t = t * t * (np.float32(3.0) - np.float32(2.0) * t)
            weight_l = t
            weight_r = np.float32(1.0) - weight_l

        new_co_l = basis_co + deform * weight_l[:, None]
        new_co_r = basis_co + deform * weight_r[:, None]
        write_key_co(new_kb_l, new_co_l)
        write_key_co(new_kb_r, new_co_r)

        add_ext_data(obj, [new_kb_l.name, new_kb_r.name])

        ext_l = prop_o.ext_data.get(new_kb_l.name)
        ext_r = prop_o.ext_data.get(new_kb_r.name)
        if self.mode == "SELECTED":
            ext_l["select"] = True
            ext_r["select"] = True

        copy_ext_info(active_ext, ext_l)
        copy_ext_info(active_ext, ext_r)

        if self.setup_rules:
            if self.remove_source:
                create_composer_rule(ext_r, "MIRROR", new_kb_l.name)
            else:
                create_composer_rule(ext_l, "+X", active_kb.name, smoothing_radius=self.smoothing_radius)
                create_composer_rule(ext_r, "-X", active_kb.name, smoothing_radius=self.smoothing_radius)

        return new_kb_l, new_kb_r


class OBJECT_OT_mio3sk_generate_opposite(Mio3SKOperator):
    bl_idname = "object.mio3sk_generate_opposite"
    bl_label = "Create Mirror Shape Keys"
    bl_description = "Generate missing shape keys from selected L/R keys"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(
        name="Mode",
        items=[("ACTIVE", "Active Shape Key", ""), ("SELECTED", "Selected Shape Keys", "")],
        options={"SKIP_SAVE"},
    )
    setup_rules: BoolProperty(
        name="Create shape sync rule", description="Create rules for continuous sync with source data", default=True
    )

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj) and obj.mode == "OBJECT"

    def invoke(self, context, event):
        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}

        selected_names = {ext.name for ext in obj.mio3sk.ext_data if ext.select}
        selected_len = len(selected_names)
        if not selected_len:
            return self.execute(context)

        if selected_names and obj.active_shape_key.name in selected_names:
            self.mode = "SELECTED"
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        obj = context.active_object
        selected_len = sum(ext.select for ext in obj.mio3sk.ext_data)
        key_blocks_len = len(obj.data.shape_keys.key_blocks) - 1
        if selected_len:
            layout.label(
                text=tt_iface("{1} of {0} shape keys selected").format(key_blocks_len, selected_len),
                icon="SHAPEKEY_DATA",
            )
        col = layout.column(heading="Mode")
        col.prop(self, "mode", expand=True)
        layout.prop(self, "setup_rules")

    def execute(self, context):
        self.start_time()

        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}

        active_kb = obj.active_shape_key
        basis_kb = obj.data.shape_keys.reference_key
        key_blocks = obj.data.shape_keys.key_blocks
        key_names = key_blocks.keys()
        before_len = len(key_names)

        selected_names = self.get_selected_names(obj, self.mode, sort=True)

        basis_co = read_key_co(basis_kb)
        mirror_indices = None
        for name in selected_names:
            mirror_name = get_mirror_name(name)
            if not mirror_name or mirror_name == name or mirror_name in key_blocks:
                continue

            if mirror_indices is None:
                mirror_indices = find_mirror_indices(basis_co)
            mirror_name = self.create_shape_key(obj, key_blocks, name, mirror_name, basis_co, mirror_indices)
            key_names.insert(key_names.index(name) + 1, mirror_name)

            # 1つの場合
            if len(selected_names) == 1:
                source_kb_idx = key_blocks.find(name)
                move_shape_key_below(obj, source_kb_idx, len(key_blocks) - 1)

        # 複数ある場合
        if len(selected_names) > 1 and len(key_names) != before_len:
            reorder_shape_keys(obj, key_names[key_names.index(selected_names[0]) :])

        obj.active_shape_key_index = key_blocks.find(active_kb.name)

        refresh_data(context, obj, check=True, group=True, filter=True)

        self.print_time()
        return {"FINISHED"}

    def create_shape_key(self, obj: Object, key_blocks, name, mirror_name, basis_co, mirror_indices):
        active_kb: ShapeKey = key_blocks[name]
        new_kb = obj.shape_key_add(name=mirror_name, from_mix=False)
        new_kb.value = 0.0  # 5.0 以降は 1.0 で追加される
        write_key_co(new_kb, mirror_shape(basis_co, read_key_co(active_kb), mirror_indices))

        add_ext_data(obj, {new_kb.name})  # extを作る

        active_ext = obj.mio3sk.ext_data.get(active_kb.name)
        ext = obj.mio3sk.ext_data.get(new_kb.name)
        copy_ext_info(active_ext, ext)

        if self.setup_rules:
            ext = obj.mio3sk.ext_data.get(new_kb.name)
            create_composer_rule(ext, "MIRROR", active_kb.name)

        return mirror_name


class OBJECT_OT_mio3sk_merge_lr(Mio3SKOperator):
    bl_idname = "object.mio3sk_merge_lr"
    bl_label = "Join L/R Shape Keys"
    bl_description = "Merge selected _L, _R shape keys into new shape key"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and valid_shape_key(obj) and obj.mode == "OBJECT"

    def execute(self, context):
        self.start_time()

        obj = context.active_object
        if not is_local_obj(obj) or not valid_shape_key(obj):
            return {"CANCELLED"}

        key_blocks = obj.data.shape_keys.key_blocks
        selected_names = {ext.name for ext in obj.mio3sk.ext_data if ext.select}

        if not selected_names:
            self.report({"WARNING"}, pgettext_rpt("No shape keys selected"))
            return {"CANCELLED"}

        lr_pairs = self.find_lr_pairs_from_selection(selected_names)

        if not lr_pairs:
            self.report({"WARNING"}, pgettext_rpt("No mergeable L/R pair found"))
            return {"CANCELLED"}

        created_pairs = []
        for base_name, l_name, r_name in lr_pairs:
            merged_kb = self.create_merged_shape_key(context, obj, key_blocks, base_name, l_name, r_name)
            if merged_kb:
                created_pairs.append((merged_kb.name, l_name, r_name))

        self.move_to_appropriate_positions(obj, key_blocks, created_pairs)

        refresh_data(context, obj, check=True, group=True, filter=True)
        self.print_time()
        return {"FINISHED"}

    def find_lr_pairs_from_selection(self, selected_names):
        """選択されたシェイプキーからL/Rペアを見つける"""
        lr_pairs = []
        processed = set()
        selected_set = set(selected_names)
        selected_lower_map = {n.lower(): n for n in selected_names}

        for name in selected_names:
            if name in processed:
                continue

            parts = parse_side_name(name)
            if not parts:
                continue

            side_kind = parts["side_kind"]
            if not side_kind:
                continue

            mirror_name = get_mirror_name(name)
            if not mirror_name or mirror_name == name:
                continue

            mirror_name_resolved = None
            if mirror_name in selected_set:
                mirror_name_resolved = mirror_name
            else:
                mirror_name_resolved = selected_lower_map.get(mirror_name.lower())

            if not mirror_name_resolved or mirror_name_resolved == name:
                continue

            base_name = "{}{}".format(parts.get("base") or "", parts.get("opt") or "")

            if side_kind == "left":
                l_name = name
                r_name = mirror_name_resolved
            else:
                l_name = mirror_name_resolved
                r_name = name

            lr_pairs.append((base_name, l_name, r_name))
            processed.add(l_name)
            processed.add(r_name)

        return lr_pairs

    def create_merged_shape_key(self, context, obj: Object, key_blocks, base_name, l_name, r_name):
        """L/Rシェイプキーから統合シェイプキーを作成"""
        l_kb = key_blocks.get(l_name)
        r_kb = key_blocks.get(r_name)

        if not l_kb or not r_kb:
            return None

        merged_kb = obj.shape_key_add(name=base_name, from_mix=False)
        merged_kb.value = 0.0  # 5.0 以降は 1.0 で追加される

        basis_co = read_key_co(obj.data.shape_keys.reference_key)
        l_co = read_key_co(l_kb)
        r_co = read_key_co(r_kb)

        x = basis_co[:, :1]
        center_co = basis_co + ((l_co - basis_co) + (r_co - basis_co))
        write_key_co(merged_kb, np.where(x > 0, l_co, np.where(x < 0, r_co, center_co)))

        l_kb.value = 0.0
        r_kb.value = 0.0

        add_ext_data(obj, {base_name})

        return merged_kb

    def move_to_appropriate_positions(self, obj, key_blocks, created_pairs):
        """統合シェイプキーをペアの直前に移動"""
        names = key_blocks.keys()
        active_name = None
        for merged_name, l_name, r_name in created_pairs:
            merged_idx = names.index(merged_name)
            target_idx = min(names.index(l_name), names.index(r_name))
            destination = get_index_below(len(names), target_idx - 1, merged_idx)
            if destination is not None:
                names.insert(destination, names.pop(merged_idx))
                active_name = merged_name

        if len(created_pairs) == 1 and active_name is not None:
            move_shape_key_to(obj, key_blocks.find(active_name), names.index(active_name))
            return

        reorder_shape_keys(obj, names[1:])
        if active_name is not None:
            obj.active_shape_key_index = key_blocks.find(active_name)


classes = [
    OBJECT_OT_mio3sk_duplicate,
    OBJECT_OT_mio3sk_generate_lr,
    OBJECT_OT_mio3sk_generate_opposite,
    OBJECT_OT_mio3sk_merge_lr,
]


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

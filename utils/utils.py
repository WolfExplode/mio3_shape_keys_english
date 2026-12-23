import bpy


def is_obj(obj):
    return obj is not None


def is_allow_type(obj):
    return obj.type in {"MESH", "CURVE", "LATTICE"}


def is_local(obj):
    return obj.library is None and obj.override_library is None


def is_local_obj(obj):
    return obj is not None and obj.library is None and obj.override_library is None


def has_shape_key(obj):
    return obj.type in {"MESH", "CURVE", "LATTICE"} and obj.data.shape_keys is not None and 0 <= obj.active_shape_key_index


def valid_shape_key(obj):
    return obj.type == "MESH" and obj.data.shape_keys is not None and 0 <= obj.active_shape_key_index


def is_sync_collection(obj):
    return is_allow_type(obj) and obj.mio3sk.syncs is not None


def clear_shape_keys_selection(key_blocks):
    if (count := len(key_blocks)) > 0 and hasattr(key_blocks[0], "select"):
        key_blocks.foreach_set("select", [False] * count)


def get_unique_name(existing_names, base_name="Group", sep=" "):
    if base_name not in existing_names:
        return base_name
    counter = len(existing_names)  # len(existing_names)
    while True:
        new_name = "{}{}{}".format(base_name, sep, str(counter))
        if new_name not in existing_names:
            return new_name
        counter += 1


def get_unique_name_windows(existing_names, base_name="Preset"):
    """Windows-style: name (1), name (2), ..."""
    import re
    match = re.match(r"^(.+?)\s*\((\d+)\)\s*$", base_name)
    if match:
        base_name = match.group(1).strip()
    if base_name not in existing_names:
        return base_name
    counter = 1
    while True:
        new_name = "{} ({})".format(base_name, counter)
        if new_name not in existing_names:
            return new_name
        counter += 1


def reorder_shape_keys(obj, names):
    """Move the named shape keys to the bottom of the list, in the given order.

    Every move operator call re-evaluates the mesh, so keep their number low.
    """
    key_blocks = obj.data.shape_keys.key_blocks
    clear_shape_keys_selection(key_blocks)

    current = key_blocks.keys()[1:]
    position = {name: i for i, name in enumerate(current)}
    moving = set(names)
    target = [name for name in current if name not in moving] + [name for name in names if name in position]
    if target == current:
        return

    active_name = obj.active_shape_key.name

    if hasattr(key_blocks[0], "select"):
        # Blender 5.1+: BOTTOM moves all selected keys and keeps their order, i.e. it is a stable
        # partition. That makes a radix sort: number the runs that are already in order, then one
        # partition per bit of the run number sorts the whole list.
        run = 0
        runs = {}
        previous = -1
        for name in target:
            if position[name] < previous:
                run += 1
            runs[name] = run
            previous = position[name]

        for bit in range(run.bit_length()):
            flags = [False] + [bool(runs[name] >> bit & 1) for name in key_blocks.keys()[1:]]
            obj.active_shape_key_index = flags.index(True)  # The active key always moves too
            key_blocks.foreach_set("select", flags)
            bpy.ops.object.shape_key_move(type="BOTTOM")
        clear_shape_keys_selection(key_blocks)
    else:
        # One key per call: the leading keys that are already in order can stay.
        stay = 0
        for name in current:
            if name == target[stay]:
                stay += 1
        wm = bpy.context.window_manager
        wm.progress_begin(0, len(target) - stay)
        for i, name in enumerate(target[stay:]):
            obj.active_shape_key_index = key_blocks.find(name)
            bpy.ops.object.shape_key_move(type="BOTTOM")
            wm.progress_update(i)
        wm.progress_end()

    obj.active_shape_key_index = key_blocks.find(active_name)


def get_index_below(count, anchor_idx, target_idx):
    """anchor_idx の直下に移動したときの target_idx の移動先。移動不要なら None"""
    if count < 2 or target_idx == anchor_idx:
        return None
    if not (0 <= anchor_idx < count and 0 <= target_idx < count):
        return None

    destination = anchor_idx if target_idx < anchor_idx else anchor_idx + 1
    destination = max(1, min(destination, count - 1))
    return None if destination == target_idx else destination


def move_shape_key_to(obj, target_idx, destination):
    """target_idx のシェイプキーを destination に移動してアクティブにする"""
    key_blocks = obj.data.shape_keys.key_blocks
    count = len(key_blocks)

    clear_shape_keys_selection(key_blocks)
    if destination == target_idx:
        return

    obj.active_shape_key_index = target_idx

    direct_moves = abs(target_idx - destination)
    top_moves = destination
    bottom_moves = count - destination

    if direct_moves > 1 and hasattr(key_blocks[0], "select"):
        names = key_blocks.keys()
        names.insert(destination, names.pop(target_idx))
        reorder_shape_keys(obj, names[1:])
    elif direct_moves <= min(top_moves, bottom_moves):
        for _ in range(direct_moves):
            bpy.ops.object.shape_key_move(type="UP" if target_idx > destination else "DOWN")
    elif top_moves <= bottom_moves:
        bpy.ops.object.shape_key_move(type="TOP")
        for _ in range(destination - 1):
            bpy.ops.object.shape_key_move(type="DOWN")
    else:
        bpy.ops.object.shape_key_move(type="BOTTOM")
        for _ in range((count - 1) - destination):
            bpy.ops.object.shape_key_move(type="UP")


def move_shape_key_below(obj, anchor_idx, target_idx):
    """target_idx のシェイプキーを anchor_idx の直下に移動する"""
    key_blocks = obj.data.shape_keys.key_blocks
    clear_shape_keys_selection(key_blocks)
    destination = get_index_below(len(key_blocks), anchor_idx, target_idx)
    if destination is not None:
        move_shape_key_to(obj, target_idx, destination)


def srgb2lnr(x):
    if x <= 0.04045:
        return x / 12.92
    else:
        return ((x + 0.055) / 1.055) ** 2.4


def is_close_color(col, target):
    """色が近似しているかどうかを判定する"""
    return abs(col.r - target[0]) < 0.0001 and abs(col.g - target[1]) < 0.0001 and abs(col.b - target[2]) < 0.0001


def pad_text(text, target_width, fillchar=" "):
    w = 0
    for ch in text:
        if ord(ch) >= 0x1100 and (
            0x1100 <= ord(ch) <= 0x115F
            or 0x2E80 <= ord(ch) <= 0xA4CF
            or 0xAC00 <= ord(ch) <= 0xD7A3
            or 0xF900 <= ord(ch) <= 0xFAFF
            or 0xFE10 <= ord(ch) <= 0xFE19
            or 0xFE30 <= ord(ch) <= 0xFE6F
            or 0xFF00 <= ord(ch) <= 0xFF60
            or 0xFFE0 <= ord(ch) <= 0xFFE6
        ):
            w += 2
        else:
            w += 1
    pad = max(0, target_width - w)
    return text + fillchar * pad

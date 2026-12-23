import bpy

addon_keymaps = []


def register():
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None:
        return

    km = kc.keymaps.new(name="Property Editor", space_type="PROPERTIES")
    for key in ("PERIOD", "NUMPAD_PERIOD"):
        kmi = km.keymap_items.new("object.mio3sk_show_active", key, "PRESS")
        addon_keymaps.append((km, kmi))


def unregister():
    for km, kmi in addon_keymaps:
        km.keymap_items.remove(kmi)
    addon_keymaps.clear()

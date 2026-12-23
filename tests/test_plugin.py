"""Tests with known answers. Runs inside Blender, start it with tests/run.py."""

import importlib
import os
import random
import sys
import tempfile
import unittest

import addon_utils
import bpy
import numpy as np
from mathutils import kdtree

PLUGIN_DIR, PATTERN = sys.argv[sys.argv.index("--") + 1 :][:2]
PACKAGE = os.path.basename(PLUGIN_DIR)
sys.path.append(os.path.dirname(PLUGIN_DIR))
if addon_utils.enable(PACKAGE, default_set=True) is None:
    raise SystemExit("Could not enable the plugin")

ops = bpy.ops


def module(name):
    return importlib.import_module("{}.{}".format(PACKAGE, name))


def read(data, prop="co"):
    co = np.empty(len(data) * 3, dtype=np.float32)
    data.foreach_get(prop, co)
    return co.reshape(-1, 3)


def write(kb, co):
    kb.data.foreach_set("co", np.asarray(co, dtype=np.float32).ravel())


class PluginTest(unittest.TestCase):
    def setUp(self):
        ops.wm.read_homefile(use_empty=True)

    def make(self, names=("k0", "k1", "k2", "k3", "k4", "k5"), size=6):
        """Grid that is symmetric on X, each key has its own random shape and value 0"""
        ops.mesh.primitive_grid_add(x_subdivisions=size, y_subdivisions=size)
        obj = bpy.context.object
        obj.shape_key_add(name="Basis", from_mix=False)
        rng = np.random.default_rng(1)
        for name in names:
            kb = obj.shape_key_add(name=name, from_mix=False)
            kb.value = 0.0
            write(kb, read(kb.data) + rng.normal(0, 0.1, (len(kb.data), 3)))
        self.refresh(obj)
        return obj, obj.data.shape_keys.key_blocks

    def refresh(self, obj):
        module("utils.ext_data").refresh_data(
            bpy.context, obj, check=True, group=True, tag=True, composer=True, filter=True
        )

    def select(self, obj, *names):
        for ext in obj.mio3sk.ext_data:
            ext["select"] = ext.name in names

    def activate(self, obj, name):
        obj.active_shape_key_index = obj.data.shape_keys.key_blocks.find(name)

    def add_synced_copy(self, obj):
        copy = obj.copy()
        copy.data = obj.data.copy()
        collection = bpy.data.collections.new("Sync")
        bpy.context.scene.collection.children.link(collection)
        collection.objects.link(obj)
        collection.objects.link(copy)
        obj.mio3sk.syncs = collection
        return copy.data.shape_keys.key_blocks

    def assertClose(self, actual, expected, tolerance=2e-6):
        self.assertLessEqual(float(np.abs(np.asarray(actual) - np.asarray(expected)).max()), tolerance)

    def mirror_of(self, co):
        """Index of the vertex on the other side, by brute force"""
        distances = np.linalg.norm((co * (-1, 1, 1))[:, None] - co[None], axis=2)
        self.assertLess(distances.min(axis=1).max(), 1e-4)
        return distances.argmin(axis=1)


class TestRegister(PluginTest):
    def test_disable_and_enable(self):
        addon_utils.disable(PACKAGE)
        self.assertFalse(hasattr(bpy.types.Object, "mio3sk"))
        self.assertIsNotNone(addon_utils.enable(PACKAGE, default_set=True))
        self.assertTrue(hasattr(bpy.types.Object, "mio3sk"))


class TestOrder(PluginTest):
    def test_sort(self):
        names = ["n{:02d}".format(i) for i in range(40)]
        shuffled = names[:]
        random.Random(2).shuffle(shuffled)
        obj, keys = self.make(shuffled, size=2)
        shapes = {kb.name: read(kb.data) for kb in keys}
        keys["n05"].relative_key = keys["n30"]
        self.activate(obj, "n07")
        for order in ("ASC", "DESC"):
            ops.object.mio3sk_sort(method="ALL", use_group=False, type=order)
            self.assertEqual(keys.keys(), ["Basis"] + (names if order == "ASC" else names[::-1]))
        self.assertEqual(obj.active_shape_key.name, "n07")
        self.assertEqual(keys["n05"].relative_key.name, "n30")
        for kb in keys:
            self.assertClose(read(kb.data), shapes[kb.name], 0)

    def test_sort_groups(self):
        obj, keys = self.make(["z", "---B", "b2", "b1", "---A", "a2", "a1"], size=2)
        ops.object.mio3sk_sort(method="GROUP")
        self.assertEqual(keys.keys(), ["Basis", "z", "---A", "a2", "a1", "---B", "b2", "b1"])
        ops.object.mio3sk_sort(method="ALL", use_group=True)
        self.assertEqual(keys.keys(), ["Basis", "z", "---A", "a1", "a2", "---B", "b1", "b2"])

    def test_move(self):
        obj, keys = self.make(size=2)
        self.activate(obj, "k1")
        ops.object.mio3sk_move(type="DOWN", move=3)
        self.assertEqual(keys.keys(), ["Basis", "k0", "k2", "k3", "k4", "k1", "k5"])
        ops.object.mio3sk_move(type="UP", move=100)
        self.assertEqual(keys.keys(), ["Basis", "k1", "k0", "k2", "k3", "k4", "k5"])
        self.assertEqual(obj.active_shape_key.name, "k1")

    def test_move_group(self):
        obj, keys = self.make(["---A", "a", "---B", "b", "---C", "c"], size=2)
        self.activate(obj, "b")
        ops.object.mio3sk_move_group(type="UP")
        self.assertEqual(keys.keys(), ["Basis", "---B", "b", "---A", "a", "---C", "c"])

    def test_move_below_with_active_key_selected(self):
        obj, keys = self.make(size=2)
        self.activate(obj, "k2")
        self.select(obj, "k0", "k2", "k5")
        ops.object.mio3sk_move_below()
        self.assertEqual(keys.keys(), ["Basis", "k1", "k2", "k0", "k5", "k3", "k4"])


class TestNewKeys(PluginTest):
    # Blender 5.0+ adds keys with value 1.0, which doubles the deformation of derived keys.

    def test_duplicate(self):
        obj, keys = self.make()
        self.activate(obj, "k1")
        ops.object.mio3sk_duplicate()
        self.assertEqual(keys.keys()[1:5], ["k0", "k1", "k1 copy", "k2"])
        self.assertEqual(keys["k1 copy"].value, 0)
        self.assertClose(read(keys["k1 copy"].data), read(keys["k1"].data), 0)

    def test_split_and_merge(self):
        obj, keys = self.make(["a", "b"])
        original = read(keys["a"].data)
        basis = read(keys["Basis"].data)
        self.activate(obj, "a")
        ops.object.mio3sk_generate_lr()
        self.assertEqual(keys.keys(), ["Basis", "a", "a_L", "a_R", "b"])
        self.assertEqual((keys["a_L"].value, keys["a_R"].value), (0, 0))
        left, right = read(keys["a_L"].data), read(keys["a_R"].data)
        self.assertClose(left[basis[:, 0] > 0], original[basis[:, 0] > 0])
        self.assertClose(left[basis[:, 0] < 0], basis[basis[:, 0] < 0])
        self.assertClose((left - basis) + (right - basis), original - basis)

        obj.shape_key_remove(keys["a"])
        self.refresh(obj)
        self.select(obj, "a_L", "a_R")
        ops.object.mio3sk_merge_lr()
        self.assertEqual(keys.keys(), ["Basis", "a", "a_L", "a_R", "b"])
        self.assertEqual(keys["a"].value, 0)
        self.assertClose(read(keys["a"].data), original)

    def test_split_ignores_basis(self):
        obj, keys = self.make(["a"])
        self.select(obj, "Basis", "a")
        ops.object.mio3sk_generate_lr(mode="SELECTED")
        self.assertEqual(keys.keys(), ["Basis", "a", "a_L", "a_R"])

    def test_generate_opposite(self):
        obj, keys = self.make(["a_L", "x", "b_R"])
        self.select(obj, "a_L", "b_R")
        ops.object.mio3sk_generate_opposite(mode="SELECTED")
        self.assertEqual(keys.keys(), ["Basis", "a_L", "a_R", "x", "b_R", "b_L"])
        self.assertEqual((keys["a_R"].value, keys["b_L"].value), (0, 0))
        basis = read(keys["Basis"].data)
        expected = basis + (read(keys["a_L"].data) - basis)[self.mirror_of(basis)] * (-1, 1, 1)
        self.assertClose(read(keys["a_R"].data), expected)

    def test_join_as_new(self):
        obj, keys = self.make()
        keys["k0"].value = 0.5
        ops.object.mio3sk_join_keys(target="NEW")
        basis = read(keys["Basis"].data)
        self.assertEqual(keys[-1].value, 0)
        self.assertClose(read(keys[-1].data), basis + (read(keys["k0"].data) - basis) * 0.5)


class TestShapes(PluginTest):
    def test_mirror_and_invert(self):
        obj, keys = self.make()
        self.activate(obj, "k1")
        basis, shape = read(keys["Basis"].data), read(keys["k1"].data)
        ops.mesh.mio3sk_mirror()
        self.assertClose(read(keys["k1"].data), basis + (shape - basis)[self.mirror_of(basis)] * (-1, 1, 1))
        shape = read(keys["k1"].data)
        ops.mesh.mio3sk_invert()
        self.assertClose(read(keys["k1"].data), basis - (shape - basis))

    def test_symmetrize(self):
        for mode in ("OBJECT", "EDIT"):
            with self.subTest(mode):
                self.setUp()
                obj, keys = self.make()
                keys["k3"].relative_key = keys["k1"]
                self.activate(obj, "k1")
                basis, shape, dependent = (read(keys[name].data) for name in ("Basis", "k1", "k3"))
                ops.object.mode_set(mode=mode)
                if mode == "EDIT":
                    ops.mesh.select_all(action="SELECT")
                ops.mesh.mio3sk_symmetrize(direction="POSITIVE_X")
                ops.object.mode_set(mode="OBJECT")
                delta = shape - basis
                from_other_side = (basis[:, 0] < 0)[:, None]
                expected = basis + np.where(from_other_side, delta[self.mirror_of(basis)] * (-1, 1, 1), delta)
                off_center = np.abs(basis[:, 0]) > 1e-6
                result = read(keys["k1"].data)
                self.assertClose(result[off_center], expected[off_center])
                # A key relative to the edited one keeps its offset from it.
                self.assertClose(read(keys["k3"].data) - result, dependent - shape)

    def test_apply_to_basis(self):
        obj, keys = self.make()
        self.activate(obj, "k1")
        before = {kb.name: read(kb.data) for kb in keys}
        delta = before["k1"] - before["Basis"]
        ops.object.mio3sk_apply_to_basis()
        self.assertClose(read(obj.data.vertices), before["k1"])
        for kb in keys:
            self.assertClose(read(kb.data), before[kb.name] + delta)

    def test_switch_with_basis(self):
        obj, keys = self.make()
        self.activate(obj, "k1")
        basis, shape = read(keys["Basis"].data), read(keys["k1"].data)
        ops.object.mio3sk_switch_with_basis()
        self.assertClose(read(keys["Basis"].data), shape)
        self.assertClose(read(keys["k1"].data), basis)

    def test_apply_mask(self):
        obj, keys = self.make()
        group = obj.vertex_groups.new(name="G")
        weights = np.zeros(len(obj.data.vertices), dtype=np.float32)
        weights[:10] = 0.25
        group.add(range(10), 0.25, "REPLACE")
        kb = keys["k1"]
        kb.vertex_group, kb.mute, kb.slider_max = "G", True, 0.5
        keys["k2"].value = 0.4
        self.activate(obj, "k1")
        basis, shape = read(keys["Basis"].data), read(kb.data)
        ops.object.mio3sk_apply_mask()
        self.assertClose(read(kb.data), basis + (shape - basis) * weights[:, None])
        self.assertEqual(kb.vertex_group, "")
        self.assertAlmostEqual(keys["k2"].value, 0.4)

    def test_smooth_keeps_linear_shape(self):
        # Interior vertices of a linear offset already are the average of their neighbors.
        obj, keys = self.make(["a"], size=8)
        basis = read(keys["Basis"].data)
        shape = basis + basis[:, :1] * (0.0, 0.0, 0.5)
        write(keys["a"], shape)
        self.activate(obj, "a")
        interior = (np.abs(basis[:, :2]) < 0.99).all(axis=1)
        for elements in (obj.data.edges, obj.data.polygons):
            elements.foreach_set("select", [False] * len(elements))
        obj.data.vertices.foreach_set("select", interior)
        bpy.context.tool_settings.mesh_select_mode = (True, False, False)
        ops.object.mode_set(mode="EDIT")
        ops.mesh.mio3sk_smooth_shape(iterations="20")
        ops.object.mode_set(mode="OBJECT")
        self.assertClose(read(keys["a"].data), shape, 1e-5)

    def test_shape_sync(self):
        obj, keys = self.make(["a", "a_L", "neg"])
        create = module("utils.ext_data").create_composer_rule
        create(obj.mio3sk.ext_data["a_L"], "+X", "a")
        create(obj.mio3sk.ext_data["neg"], "INVERT", "a", value=0.5)
        self.refresh(obj)
        keys["a"].value = 0.3
        ops.object.mio3sk_composer_apply(all=True)
        basis = read(keys["Basis"].data)
        delta = read(keys["a"].data) - basis
        weight = (np.sign(basis[:, :1]) + 1) / 2
        self.assertClose(read(keys["a_L"].data), basis + delta * weight)
        self.assertClose(read(keys["neg"].data), basis - delta * 0.5)
        self.assertAlmostEqual(keys["a"].value, 0.3)

    def test_apply_modifier(self):
        obj, keys = self.make(["a", "b"])
        keys["b"].value = 0.4
        keys["b"].mute = True
        shape = read(keys["a"].data)
        modifier = obj.modifiers.new("Move", "DISPLACE")
        modifier.direction, modifier.mid_level = "Z", 0.0
        ops.object.mio3sk_modifier_apply(apply_modifiers=[{"name": "Move", "selected": True}])
        keys = obj.data.shape_keys.key_blocks
        self.assertEqual(keys.keys(), ["Basis", "a", "b"])
        self.assertClose(read(keys["a"].data), shape + (0, 0, 1))
        self.assertAlmostEqual(keys["b"].value, 0.4)
        self.assertTrue(keys["b"].mute)


class TestTransfer(PluginTest):
    def transfer(self, make, mapping, levels=1):
        """Transfer onto a subdivided copy, the same subdivision of the shape is the answer"""
        make()
        source = bpy.context.object
        source.modifiers.new("Tri", "TRIANGULATE")
        ops.object.modifier_apply(modifier="Tri")
        basis = read(source.data.vertices)
        delta = np.stack([np.sin(3 * basis[:, 1]), basis[:, 0] * basis[:, 2], np.cos(2 * basis[:, 0])], axis=1) * 0.3
        objects = []
        for co in (basis, basis + delta):
            obj = source.copy()
            obj.data = source.data.copy()
            bpy.context.collection.objects.link(obj)
            obj.data.vertices.foreach_set("co", co.astype(np.float32).ravel())
            bpy.context.view_layer.objects.active = obj
            if levels:
                modifier = obj.modifiers.new("Sub", "SUBSURF")
                modifier.subdivision_type, modifier.levels = "SIMPLE", levels
                ops.object.modifier_apply(modifier="Sub")
            objects.append(obj)
        target, answer = objects

        source.shape_key_add(name="Basis", from_mix=False)
        write(source.shape_key_add(name="smile", from_mix=False), basis + delta)
        source.active_shape_key_index = 1
        ops.object.select_all(action="DESELECT")
        source.select_set(True)
        target.select_set(True)
        bpy.context.view_layer.objects.active = target
        ops.object.mio3sk_transfer_shape_key(method="KEY", transfer="SMART", target="ACTIVE", mapping_mode=mapping)
        return read(target.data.shape_keys.key_blocks["smile"].data), read(answer.data.vertices)

    def test_uv(self):
        shapes = {
            "grid": lambda: ops.mesh.primitive_grid_add(x_subdivisions=8, y_subdivisions=8),
            "cube, every edge is a seam": lambda: ops.mesh.primitive_cube_add(),
            "sphere, one seam": lambda: ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8),
            "icosphere, many seams": lambda: ops.mesh.primitive_ico_sphere_add(subdivisions=3),
        }
        for name, make in shapes.items():
            for levels in (0, 1):
                with self.subTest(name, levels=levels):
                    self.setUp()
                    self.assertClose(*self.transfer(make, "UV", levels), 1e-5)

    def test_position_same_mesh(self):
        make = lambda: ops.mesh.primitive_ico_sphere_add(subdivisions=3)
        self.assertClose(*self.transfer(make, "POSITION", levels=0), 1e-5)


class TestKeepsUserState(PluginTest):
    def test_values_and_mutes(self):
        for name in ("mio3sk_select_all_error", "mio3sk_generate_mesh"):
            with self.subTest(name):
                self.setUp()
                obj, keys = self.make()
                keys["k1"].value = 0.4
                keys["k2"].mute = True
                self.select(obj, "k2")
                getattr(ops.object, name)()
                self.assertAlmostEqual(keys["k1"].value, 0.4)
                self.assertTrue(keys["k2"].mute)

    def test_generate_mesh_from_muted_key(self):
        obj, keys = self.make()
        keys["k2"].mute = True
        self.select(obj, "k2")
        ops.object.mio3sk_generate_mesh()
        self.assertClose(read(bpy.data.objects["Grid_k2"].data.vertices), read(keys["k2"].data))


class TestSyncAndLists(PluginTest):
    def test_all_values_are_synced(self):
        obj, keys = self.make()
        synced = self.add_synced_copy(obj)
        synced["k0"].slider_max = 0.5  # Can never match, must not hold up the others
        for name in ("k0", "k2", "k4"):
            keys[name].value = 0.8
        module("subscribe").callback_shapekey_value()
        self.assertClose([kb.value for kb in synced[1:]], [0.5, 0, 0.8, 0, 0.8, 0])

    def test_rename_mirrors_other_side(self):
        obj, keys = self.make(["a_L", "a_R", "b"])
        keys["a_L"].name = "smile_L"
        module("subscribe").callback_name()
        self.assertEqual(keys.keys(), ["Basis", "smile_L", "smile_R", "b"])
        self.assertEqual(set(obj.mio3sk.ext_data.keys()), set(keys.keys()))

    def test_batch_rename_updates_rules(self):
        obj, keys = self.make(["old_a", "old_b"])
        module("utils.ext_data").create_composer_rule(obj.mio3sk.ext_data["old_b"], "ALL", "old_a")
        ops.object.mio3sk_replace(rename_search="old", rename_replace="new")
        self.assertEqual(keys.keys(), ["Basis", "new_a", "new_b"])
        self.assertEqual(obj.mio3sk.ext_data["new_b"].composer_source.keys(), ["new_a"])

    def hidden(self, obj):
        self.refresh(obj)
        return {ext.name for ext in obj.mio3sk.ext_data if ext.filter_flag}

    def test_filters(self):
        obj, keys = self.make(["x", "---A", "a1", "a2", "---B", "b1"], size=2)
        prop = obj.mio3sk
        self.assertEqual(self.hidden(obj), set())
        prop.ext_data["---A"]["is_group_close"] = True
        self.assertEqual(self.hidden(obj), {"a1", "a2"})
        prop.filter_name = "A1"  # A match opens its group
        self.assertEqual(self.hidden(obj), {"x", "a2", "---B", "b1"})
        ops.object.mio3sk_clear_filter()
        self.assertEqual(self.hidden(obj), set())
        keys["a2"].value = 0.5
        prop.filter_used = True
        self.assertEqual(self.hidden(obj), {"x", "a1", "b1"})

    def test_removing_unknown_tag_keeps_the_others(self):
        obj, keys = self.make(size=2)
        obj.mio3sk.tag_list.add()["name"] = "T"
        obj.mio3sk.ext_data["k0"].tags.add().name = "T"
        ops.object.mio3sk_tag_list_remove(tag="missing")
        self.assertEqual(obj.mio3sk.ext_data["k0"].tags.keys(), ["T"])

    def test_keyframes(self):
        obj, keys = self.make(["a", "b"], size=2)
        ops.object.mio3sk_keyframe(method="ALL", action="REMOVE")  # No animation yet
        ops.object.mio3sk_keyframe(method="ALL", action="ADD")
        self.assertTrue(keys.id_data.animation_data.action)
        ops.object.mio3sk_keyframe(method="ALL", action="REMOVE")
        for kb in keys[1:]:  # Nothing left to delete
            with self.assertRaises(RuntimeError):
                if not kb.keyframe_delete("value"):
                    raise RuntimeError

    def test_csv_import(self):
        obj, keys = self.make(["a"], size=2)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "keys.csv")
            with open(path, "w", encoding="utf-8") as f:
                f.write("あ\n\nb\n")
            ops.object.mio3sk_add_file(filepath=path)
        self.assertEqual(keys.keys(), ["Basis", "a", "あ", "b"])


class TestNearestPoints(unittest.TestCase):
    def test_same_as_kdtree(self):
        rng = np.random.default_rng(3)
        half = rng.normal(size=(500, 3))
        grid = np.round(half, 1)
        grid[:50, 0] = -0.0
        flip = np.array((-1, 1, 1))
        cases = {
            "exact mirror": np.vstack([half, half * flip]),
            "almost mirrored": np.vstack([half, half * flip + rng.normal(0, 1e-5, half.shape)]),
            "coincident points": np.vstack([grid, grid * flip]),
            "one point": half[:1],
        }
        for name, points in cases.items():
            with self.subTest(name):
                points = points.astype(np.float32)
                queries = points * flip.astype(np.float32)
                tree = kdtree.KDTree(len(points))
                for i, co in enumerate(points):
                    tree.insert(co, i)
                tree.balance()
                expected = [tree.find(co)[1:] for co in queries]
                indices, distances = module("utils.mesh").NearestPoints(points).find(queries)
                self.assertEqual(indices.tolist(), [index for index, _ in expected])
                self.assertEqual(distances.tolist(), [distance for _, distance in expected])


if __name__ == "__main__":
    tests = unittest.TestLoader().loadTestsFromModule(sys.modules[__name__])
    tests = [test for case in tests for test in case if PATTERN.lower() in test.id().lower()]
    if not tests:
        sys.exit("No test matches '{}'".format(PATTERN))
    if not unittest.TextTestRunner(verbosity=0).run(unittest.TestSuite(tests)).wasSuccessful():
        sys.exit(1)

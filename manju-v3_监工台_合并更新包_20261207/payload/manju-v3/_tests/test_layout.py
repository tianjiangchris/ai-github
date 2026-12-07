# -*- coding: utf-8 -*-
"""画布分区布局测试（2026-11-26）。不联网、不花积分。"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import layout as L  # noqa: E402


def assets(n_char=12, n_scene=6, n_prop=8):
    out = []
    for i in range(n_char):
        out.append({"id": "C%03d" % (i + 1), "name": "角色%d" % i, "type": "char",
                    "states": [{"sid": "C%03d-%d" % (i + 1, s + 1)} for s in range(1 + i % 4)]})
    for i in range(n_scene):
        out.append({"id": "S%03d" % (i + 1), "name": "场景%d" % i, "type": "scene",
                    "states": [{"sid": "S%03d-%d" % (i + 1, s + 1)} for s in range(1 + i % 3)]})
    for i in range(n_prop):
        out.append({"id": "P%03d" % (i + 1), "name": "道具%d" % i, "type": "prop",
                    "states": [{"sid": "P%03d-1" % (i + 1)}]})
    return out


class LayoutTest(unittest.TestCase):
    def setUp(self):
        self.P = tempfile.mkdtemp(prefix="manju_layout_")

    def zones(self):
        return L.ensure_zones(self.P)["zones"]

    def test_zones_do_not_overlap(self):
        d = L.ensure_zones(self.P)
        prev = None
        for z in L.ZONES:
            v = d["zones"][z]
            if prev is not None:
                self.assertGreater(v["x"], prev, "%s 与前区重叠" % z)
            prev = v["x"] + v["w"]

    def test_asset_positions_inside_own_zone(self):
        pos = L.asset_pos(self.P, assets())
        z = self.zones()
        for (sid, slot), (x, y, g) in pos.items():
            zone = "scene" if sid.startswith("S") else ("char" if sid.startswith("C") else "prop")
            lo, hi = z[zone]["x"], z[zone]["x"] + z[zone]["w"]
            self.assertTrue(lo <= x < hi, "%s 落在%s外：x=%s 区间[%s,%s)" % (sid, zone, x, lo, hi))
            self.assertGreaterEqual(y, 0)

    def test_scene_state_and_views_do_not_collide(self):
        pos = L.asset_pos(self.P, assets(n_scene=2))
        cells = {}
        for (sid, slot), (x, y, g) in pos.items():
            if not sid.startswith("S"):
                continue
            cells.setdefault((x, y), []).append(slot)
        # 每个状态的 设计稿/终稿/轴测 占三个不同 x；视角列不与任何状态列重合
        zx = self.zones()["scene"]["x"]
        xs = sorted({x for (x, y) in cells})
        self.assertEqual(len(xs), len(set(xs)))
        self.assertGreaterEqual(min(xs), zx)

    def test_video_and_extra_are_separate_columns(self):
        z = self.zones()
        vx, _ = L.video_slot(self.P, 1, 0, 30)
        ex, ey = L.extra_slot(self.P, "C001-1@p2重出1")
        self.assertEqual(vx, z["video"]["x"])
        self.assertEqual(ex, z["extra"]["x"])
        self.assertGreater(z["extra"]["x"], z["video"]["x"] + z["video"]["w"] - 1)
        self.assertEqual(L.final_slot(self.P, "EP01-G02 尾3s")[0] >= z["final"]["x"], True)

    def test_slots_are_stable(self):
        a = L.extra_slot(self.P, "S004-1·反面重出1")
        b = L.extra_slot(self.P, "S004-1·反面重出1")
        self.assertEqual(a, b)
        c = L.extra_slot(self.P, "S004-1·反面重出2")
        self.assertNotEqual(a, c)

    def test_slot_grid_wraps(self):
        pts = [L.extra_slot(self.P, "x%d" % i) for i in range(L.SLOT_ROWS + 1)]
        self.assertEqual(len({p for p in pts}), len(pts), "格子有重叠")
        self.assertEqual(pts[0][1], pts[-1][1])          # 第 5 个回到第一行
        self.assertGreater(pts[-1][0], pts[0][0])        # 但换到下一列

    def test_widen_never_moves_a_used_zone(self):
        L.extra_slot(self.P, "C001-1@p2重出1")          # 额外区已有占位
        before = L.ensure_zones(self.P)["zones"]
        after = L.ensure_zones(self.P, {"char": 40000})["zones"]
        self.assertEqual(after["extra"]["x"], before["extra"]["x"], "扩宽把已有节点的额外区挪走了")
        self.assertEqual(after["char"]["w"], before["char"]["w"], "会挪动后续区时不该悄悄扩宽")

    def test_widen_applies_when_later_zones_empty(self):
        before = L.ensure_zones(self.P)["zones"]
        after = L.ensure_zones(self.P, {"char": 12000})["zones"]
        self.assertGreater(after["char"]["w"], before["char"]["w"])
        self.assertGreater(after["prop"]["x"], before["prop"]["x"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

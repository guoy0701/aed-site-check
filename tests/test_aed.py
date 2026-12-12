# -*- coding: utf-8 -*-
"""aed_site_check 单元测试。运行：python -m unittest discover -s tests -v"""

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aed_site_check as asc  # noqa: E402


def run_main(argv):
    """跑 main() 并返回 (stdout 文本, 返回值)。"""
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = asc.main(argv)
    return buf.getvalue(), rc


def make_pair(dist_m, kind="public", floors=0):
    """构造一个点：水平 dist_m、跨 floors 层，最近 AED 在原点同层。"""
    point = {"id": "P", "x": dist_m, "y": 0.0, "floor": floors}
    aed = {"id": "A", "x": 0.0, "y": 0.0, "floor": 0}
    return point, [aed]


class TestCoverJudgement(unittest.TestCase):
    """口径判定：北京“短于”、深圳“二选一”。"""

    def judge(self, point, aeds, kind=None, speed=1.0, detour=1.0, floor_sec=15.0):
        if kind:
            point["kind"] = kind
        r = asc.judge_point(point, aeds, speed, detour, floor_sec)
        return r

    def test_public_same_floor_150m_fail_140m_pass(self):
        # 步速1.0、绕行1.0、同层单程 150 m、kind=public → 往返 300 s，不通过
        point, aeds = make_pair(150.0)
        r = self.judge(point, aeds, kind="public")
        self.assertFalse(r["pass"])
        self.assertAlmostEqual(r["round_trip_s"], 300.0)
        # 单程 140 m → 280 s 通过
        point, aeds = make_pair(140.0)
        r = self.judge(point, aeds, kind="public")
        self.assertTrue(r["pass"])
        self.assertAlmostEqual(r["round_trip_s"], 280.0)

    def test_medical_boundary(self):
        # kind=medical 单程 90 m → 180 s 不通过（等于不算通过）
        point, aeds = make_pair(90.0)
        r = self.judge(point, aeds, kind="medical")
        self.assertFalse(r["pass"])
        self.assertAlmostEqual(r["round_trip_s"], 180.0)
        # 89 m 通过
        point, aeds = make_pair(89.0)
        r = self.judge(point, aeds, kind="medical")
        self.assertTrue(r["pass"])

    def test_cross_floor(self):
        # 跨 2 层、水平 100 m、floor-sec 15 → 单程 130 s，往返 260 s，public 通过
        point, aeds = make_pair(100.0, floors=2)
        r = self.judge(point, aeds, kind="public")
        self.assertAlmostEqual(r["one_way_s"], 130.0)
        self.assertAlmostEqual(r["round_trip_s"], 260.0)
        self.assertTrue(r["pass"])

    def test_sz_rules(self):
        # sz1 直线 320 m、单程 320 s → 不通过（两条都不满足）
        point, aeds = make_pair(320.0)
        r = self.judge(point, aeds, kind="sz1")
        self.assertFalse(r["pass"])
        # sz2 直线 590 m → 通过（≤600 m）
        point, aeds = make_pair(590.0)
        r = self.judge(point, aeds, kind="sz2")
        self.assertTrue(r["pass"])
        # sz1 半径不满足但时间满足也通过：300 m 内
        point, aeds = make_pair(299.0)
        r = self.judge(point, aeds, kind="sz1")
        self.assertTrue(r["pass"])

    def test_detour_and_speed(self):
        # 绕行系数 1.2：130 m × 1.2 = 156 s 单程 → 往返 312 > 300 不通过
        point, aeds = make_pair(130.0)
        r = self.judge(point, aeds, kind="public", detour=1.2)
        self.assertFalse(r["pass"])
        # 步速 1.5 m/s：140 m → 93.3 s 单程 → 通过
        point, aeds = make_pair(140.0)
        r = self.judge(point, aeds, kind="public", speed=1.5)
        self.assertTrue(r["pass"])

    def test_nearest_picked_by_time(self):
        # 两个 AED：近的同层 vs 远的跨很多层，按单程用时选最近
        point = {"id": "P", "x": 100.0, "y": 0.0, "floor": 1}
        aeds = [
            {"id": "FAR", "x": 500.0, "y": 0.0, "floor": 1},
            {"id": "NEAR", "x": 0.0, "y": 0.0, "floor": 1},
        ]
        r = self.judge(point, aeds, kind="public")
        self.assertEqual(r["nearest"], "NEAR")


class TestGreedyCover(unittest.TestCase):
    def test_greedy_recommend(self):
        aeds = [{"id": "A", "x": 0.0, "y": 0.0, "floor": 0}]
        points = []
        for i, x in enumerate((100.0, 500.0, 900.0)):
            points.append({"id": "P%d" % i, "x": x, "y": 0.0, "floor": 0, "kind": "public"})
        cands = [
            {"id": "C1", "x": 480.0, "y": 0.0, "floor": 0},   # 覆盖 P1、P2
            {"id": "C2", "x": 100.0, "y": 0.0, "floor": 0},   # 覆盖 P0（其实 A 已够近? 100m→200s<300 通过）
        ]
        # P0 距 A 100 m → 往返 200 s 已通过；P1 500 m、P2 900 m 未过
        picks, still = asc.greedy_cover(points, aeds, cands, 1.0, 1.0, 15.0)
        self.assertEqual(picks[0]["id"], "C1")
        self.assertEqual(still, ["P2"])


class TestCount(unittest.TestCase):
    """成都 2026 版数量口径。"""

    def test_airport_floors(self):
        # 机场 floor_areas=90000;30000;40000 → 3+1+1=5 台（40000 恰好不加）
        n = asc.chengdu_min_units("机场航站楼", [90000.0, 30000.0, 40000.0], 0, 0)
        self.assertEqual(n, 5)

    def test_nursing_home_beds(self):
        # 养老 301 床 → 2
        self.assertEqual(asc.chengdu_min_units("养老机构", [], 301, 0), 2)
        # 养老 300 床 → 1
        self.assertEqual(asc.chengdu_min_units("养老机构", [], 300, 0), 1)

    def test_university_campuses(self):
        # 高校 2 校区 → 6
        self.assertEqual(asc.chengdu_min_units("高校", [], 0, 2), 6)

    def test_middle_school(self):
        # 普通中学 → 1
        self.assertEqual(asc.chengdu_min_units("中学", [], 0, 1), 1)


class TestLedger(unittest.TestCase):
    TODAY = date(2026, 12, 12)

    def base_row(self, **kw):
        row = {
            "aed_id": "L01",
            "last_weekly": "2026-12-10",
            "last_quarterly": "2026-11-01",
            "pad_expiry": "2027-06-30",
            "battery_expiry": "2027-06-30",
            "trained_staff": "12",
            "records_since": "2023-01-01",
        }
        row.update(kw)
        return row

    def issues(self, row, warn_days=60):
        return asc.check_ledger_row(row, self.TODAY, warn_days)

    def test_weekly_overdue(self):
        # today=2026-12-12，last_weekly=2026-12-01 → 周检逾期
        issues = self.issues(self.base_row(last_weekly="2026-12-01"))
        self.assertTrue(any("周检逾期" in s for s in issues), issues)

    def test_quarterly_overdue(self):
        issues = self.issues(self.base_row(last_quarterly="2026-08-01"))
        self.assertTrue(any("季检逾期" in s for s in issues), issues)

    def test_pad_near_expiry(self):
        # pad_expiry=2027-01-20、warn 60 → 临期
        issues = self.issues(self.base_row(pad_expiry="2027-01-20"), warn_days=60)
        self.assertTrue(any("电极片临期" in s for s in issues), issues)

    def test_pad_expired(self):
        issues = self.issues(self.base_row(pad_expiry="2026-11-01"))
        self.assertTrue(any("电极片已过期" in s for s in issues), issues)

    def test_trained_staff_low(self):
        issues = self.issues(self.base_row(trained_staff="9"))
        self.assertTrue(any("持证" in s for s in issues), issues)

    def test_records_short(self):
        # 记录起始 2025-06-01，到 2026-12-12 不足 730 天
        issues = self.issues(self.base_row(records_since="2025-06-01"))
        self.assertTrue(any("记录覆盖不足" in s for s in issues), issues)

    def test_clean_row(self):
        self.assertEqual(self.issues(self.base_row()), [])

    def test_records_new_install_ok(self):
        # 2025-06-01 装机、从装机起就有记录：不足 2 年但不算问题
        issues = self.issues(self.base_row(records_since="2025-06-01", installed="2025-06-01"))
        self.assertFalse(any("记录" in s for s in issues), issues)

    def test_records_gap_after_install(self):
        issues = self.issues(self.base_row(records_since="2025-06-01", installed="2024-03-01"))
        self.assertTrue(any("装机后有记录缺失" in s for s in issues), issues)


class TestScore(unittest.TestCase):
    def write_score_csv(self, path, levels):
        with open(path, "w", encoding="utf-8") as f:
            f.write("item,level\n")
            for i, lv in enumerate(levels):
                f.write("第%d项,%s\n" % (i + 1, lv))

    def test_pass_16(self):
        # 7 完全 + 2 不完全 + 1 不满足 → 16 分 可以安装
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            path = f.name
        try:
            self.write_score_csv(path, ["完全"] * 7 + ["不完全"] * 2 + ["不满足"])
            out, rc = run_main(["score", path])
            self.assertEqual(rc, 0)
            self.assertIn("合计 16 分", out)
            self.assertIn("可以安装", out)
        finally:
            os.unlink(path)

    def test_fail_13(self):
        # 6 完全 + 1 不完全 → 13 分 应重新选点（其余 3 项留空按非法处理则另测，此处补满 10 行）
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            path = f.name
        try:
            self.write_score_csv(path, ["完全"] * 6 + ["不完全"] + ["不满足"] * 3)
            out, rc = run_main(["score", path])
            self.assertEqual(rc, 0)
            self.assertIn("合计 13 分", out)
            self.assertIn("应重新选点", out)
        finally:
            os.unlink(path)


class TestCliEndToEnd(unittest.TestCase):
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def test_cover_examples(self):
        out, rc = run_main([
            "cover",
            os.path.join(self.ROOT, "examples", "aeds.csv"),
            os.path.join(self.ROOT, "examples", "points.csv"),
        ])
        self.assertEqual(rc, 0)
        self.assertIn("point_id,kind,nearest", out)
        self.assertIn("盲区", out)

    def test_count_examples(self):
        out, rc = run_main(["count", os.path.join(self.ROOT, "examples", "sites.csv")])
        self.assertEqual(rc, 0)
        self.assertIn("min_required", out)
        # 机场 5 台缺口 4
        self.assertIn("机场航站楼,5,1,4", out)

    def test_ledger_examples(self):
        out, rc = run_main([
            "ledger", os.path.join(self.ROOT, "examples", "ledger.csv"),
            "--today", "2026-12-12",
        ])
        self.assertEqual(rc, 0)
        self.assertIn("周检逾期", out)
        self.assertIn("电极片临期", out)

    def test_score_examples(self):
        out, rc = run_main(["score", os.path.join(self.ROOT, "examples", "score.csv")])
        self.assertEqual(rc, 0)
        self.assertIn("合计 16 分", out)
        self.assertIn("可以安装", out)


if __name__ == "__main__":
    unittest.main()
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""aed-site-check：公共场所 AED（自动体外除颤器）布点覆盖与台账核对工具。

纯 Python 标准库实现，提供四个子命令：

  cover   按步行时间/辐射半径口径核对每个需求点到最近 AED 的取用时限
  count   按成都 2026 版规范数量口径核算各类场所最低配置台数
  ledger  按台账（周检、季检、电极片/电池效期、持证人数、记录年限）核对
  score   北京 DB11/T 2564—2026 附录A 选点自评表打分

依据（详见 README.md）：
  - 北京 DB11/T 2564—2026《公共场所自动体外除颤器配置与管理规范》
    5.2 医疗机构往返<3 min；5.3/5.4c 社区与其他公共场所往返<5 min；
    8.1 记录保存 2 年以上；附录A 自评 10 项×2 分，≥14 可装。
  - 深圳 DB4403/T 318—2023《公共场所自动体外除颤器建设与管理规范》
    6.2.1 一类≤300 m 或直线步行 3～5 min；6.2.2 二类≤600 m 或 3～10 min
    （二选一满足其一即可）；7.3 每台≥10 名持证救护员；
    7.7 每周项/每季度项检查频次。
  - 成都 2026 版规范数量口径（交通场站、轨交、体育场馆、学校、养老机构），
    出自转载，以成都卫健委原文为准。

注意：步行时间与楼层耗时均为简化假设，速度等参数可用命令行修改。
本工具仅作辅助核算，不构成合规结论。
"""

import argparse
import csv
import math
import sys
from datetime import date, datetime

# ---------------------------------------------------------------------------
# 常量与默认口径
# ---------------------------------------------------------------------------

DEFAULT_SPEED = 1.0        # 步行速度 m/s（假设值，可改）
DEFAULT_DETOUR = 1.0       # 绕行系数：实际步行距离 ≈ 直线距离 × detour（假设值）
DEFAULT_FLOOR_SEC = 15.0   # 每层楼折算秒数（爬楼/等电梯等，假设值）
DEFAULT_WARN_DAYS = 60     # 电极片/电池临期预警天数
WEEKLY_LIMIT_DAYS = 7      # 深圳 7.7a 每周至少 1 次 → 超过 7 天判逾期
QUARTERLY_LIMIT_DAYS = 92  # 深圳 7.7b 每季度至少 1 次 → 超过 92 天判逾期
RECORD_KEEP_DAYS = 730     # 北京 8.1d 记录保存 2 年以上
MIN_TRAINED_STAFF = 10     # 深圳 7.3 每台≥10 名持证救护员
SCORE_PASS = 14            # 北京附录A：合计≥14 可安装

# 北京口径（“短于”，等于不算通过）
BJ_ROUNDTRIP_MEDICAL_S = 180.0    # 5.2 医疗机构往返 < 3 min
BJ_ROUNDTRIP_PUBLIC_S = 300.0     # 5.3/5.4c 社区与其他公共场所往返 < 5 min

# 深圳口径（单条件判定，两条任一满足即通过；半径用直线距离，不乘绕行系数）
SZ1_RADIUS_M = 300.0       # 6.2.1 一类：服务辐射半径 ≤ 300 m
SZ1_TIME_S = 300.0         # 6.2.1 一类：直线步行 3~5 min（取上限 5 min）
SZ2_RADIUS_M = 600.0       # 6.2.2 二类：服务辐射半径 ≤ 600 m
SZ2_TIME_S = 600.0         # 6.2.2 二类：直线步行 3~10 min（取上限 10 min 从宽）

KINDS = ("medical", "community", "public", "sz1", "sz2")

# 成都数量口径（出自转载，以成都卫健委原文为准）：
#   交通场站旅客服务楼层每层≥1，单层服务区每超 4 万㎡加 1
#   轨道交通每站≥1；体育场馆每层≥1
#   学校≥1，高校每校区≥3
#   养老机构≥1，>300 床≥2
CHENGDU_AREA_PER_FLOOR_M2 = 40000.0


# ---------------------------------------------------------------------------
# CSV 读取
# ---------------------------------------------------------------------------

def read_csv_rows(path):
    """读 CSV，返回 dict 列表；键与值均去首尾空白。utf-8-sig 兼容 BOM。"""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = []
        for row in csv.DictReader(f):
            rows.append({(k or "").strip(): (v or "").strip() for k, v in row.items() if k})
        return rows


def parse_float(text, field, path=None):
    try:
        return float(text)
    except (TypeError, ValueError):
        where = "" if path is None else "（%s）" % path
        raise SystemExit("字段 %s 不是数字：%r%s" % (field, text, where))


def parse_int(text, field, default=0):
    text = (text or "").strip()
    if not text:
        return default
    try:
        return int(float(text))
    except ValueError:
        raise SystemExit("字段 %s 不是整数：%r" % (field, text))


def parse_date(text, field):
    text = (text or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise SystemExit("字段 %s 不是日期（应为 YYYY-MM-DD）：%r" % (field, text))


# ---------------------------------------------------------------------------
# cover：覆盖核对
# ---------------------------------------------------------------------------

def load_aeds(rows, path):
    aeds = []
    for r in rows:
        aeds.append({
            "id": r.get("id", ""),
            "x": parse_float(r.get("x"), "x", path),
            "y": parse_float(r.get("y"), "y", path),
            "floor": parse_int(r.get("floor"), "floor"),
        })
    return aeds


def load_points(rows, path):
    points = []
    for r in rows:
        kind = r.get("kind", "").strip()
        if kind not in KINDS:
            raise SystemExit(
                "points.csv 第 %r 行 kind=%r 非法，允许：%s" % (r.get("id", "?"), kind, "/".join(KINDS)))
        points.append({
            "id": r.get("id", ""),
            "x": parse_float(r.get("x"), "x", path),
            "y": parse_float(r.get("y"), "y", path),
            "floor": parse_int(r.get("floor"), "floor"),
            "kind": kind,
        })
    return points


def straight_m(p1, p2):
    return math.hypot(p1["x"] - p2["x"], p1["y"] - p2["y"])


def one_way_s(dist_m, floor_diff, speed, detour, floor_sec):
    """单程用时（秒）= 水平距离×绕行系数÷步速 + |楼层差|×每层秒数。"""
    return dist_m * detour / speed + abs(floor_diff) * floor_sec


def check_kind(kind, dist_straight_m, one_way):
    """按口径判定 (是否通过, 规则说明)。北京口径为“短于”，等于不通过。"""
    if kind == "medical":
        rt = 2.0 * one_way
        ok = rt < BJ_ROUNDTRIP_MEDICAL_S
        return ok, "北京5.2 医疗往返<%.0fs" % BJ_ROUNDTRIP_MEDICAL_S
    if kind in ("community", "public"):
        rt = 2.0 * one_way
        ok = rt < BJ_ROUNDTRIP_PUBLIC_S
        label = "社区" if kind == "community" else "其他公共场所"
        return ok, "北京5.3/5.4c %s往返<%.0fs" % (label, BJ_ROUNDTRIP_PUBLIC_S)
    if kind == "sz1":
        ok = dist_straight_m <= SZ1_RADIUS_M or one_way <= SZ1_TIME_S
        return ok, "深圳6.2.1 直线≤%.0fm 或 单程≤%.0fs 任一" % (SZ1_RADIUS_M, SZ1_TIME_S)
    if kind == "sz2":
        ok = dist_straight_m <= SZ2_RADIUS_M or one_way <= SZ2_TIME_S
        return ok, "深圳6.2.2 直线≤%.0fm 或 单程≤%.0fs 任一" % (SZ2_RADIUS_M, SZ2_TIME_S)
    raise SystemExit("未知 kind：%r" % kind)


def judge_point(point, aeds, speed, detour, floor_sec):
    """找单程用时最近的 AED 并按 point 的 kind 判定。无 AED 时返回 None。"""
    best = None
    for a in aeds:
        d = straight_m(point, a)
        ow = one_way_s(d, point["floor"] - a["floor"], speed, detour, floor_sec)
        key = (ow, d)
        if best is None or key < best[0]:
            best = (key, a, d, ow)
    if best is None:
        return {
            "point_id": point["id"], "kind": point["kind"],
            "nearest": "", "straight_m": "", "one_way_s": "", "round_trip_s": "",
            "rule": "", "pass": False, "blind": True,
        }
    _, aed, d, ow = best
    ok, rule = check_kind(point["kind"], d, ow)
    return {
        "point_id": point["id"], "kind": point["kind"],
        "nearest": aed["id"],
        "straight_m": round(d, 1),
        "one_way_s": round(ow, 1),
        "round_trip_s": round(2.0 * ow, 1),
        "rule": rule,
        "pass": ok,
        "blind": not ok,
    }


def greedy_cover(points, aeds, candidates, speed, detour, floor_sec):
    """贪心最大覆盖：从候选点里每次选能新覆盖最多未覆盖点的，直到全覆盖或候选用完。

    返回 (推荐序列, 仍未覆盖的 point_id 列表)。
    """
    extra = list(aeds)
    uncovered = [p for p in points if not judge_point(p, extra, speed, detour, floor_sec)["pass"]]
    picks = []
    pool = list(candidates)
    while uncovered and pool:
        best_cand, best_new = None, -1
        for c in pool:
            trial = extra + [c]
            new = sum(1 for p in uncovered if judge_point(p, trial, speed, detour, floor_sec)["pass"])
            if new > best_new:
                best_new, best_cand = new, c
        if best_cand is None or best_new <= 0:
            break
        picks.append(best_cand)
        pool.remove(best_cand)
        extra.append(best_cand)
        uncovered = [p for p in uncovered
                     if not judge_point(p, extra, speed, detour, floor_sec)["pass"]]
    return picks, [p["id"] for p in uncovered]


COVER_FIELDS = ["point_id", "kind", "nearest", "straight_m", "one_way_s",
                "round_trip_s", "rule", "pass", "blind"]


def cmd_cover(args):
    aeds = load_aeds(read_csv_rows(args.aeds), args.aeds)
    points = load_points(read_csv_rows(args.points), args.points)
    speed = parse_float(args.speed, "speed")
    detour = parse_float(args.detour, "detour")
    floor_sec = parse_float(args.floor_sec, "floor-sec")

    results = [judge_point(p, aeds, speed, detour, floor_sec) for p in points]
    lines = [",".join(COVER_FIELDS)]
    for r in results:
        lines.append(",".join(str(r[k]) for k in COVER_FIELDS))
    blind = [r for r in results if r["blind"]]
    print("\n".join(lines))
    print("# 共 %d 个需求点，未通过 %d 个（盲区）：%s"
          % (len(results), len(blind), "、".join(r["point_id"] for r in blind) or "无"))

    if args.candidates:
        cands = load_aeds(read_csv_rows(args.candidates), args.candidates)
        picks, still = greedy_cover(points, aeds, cands, speed, detour, floor_sec)
        print("# 候选点贪心推荐新增 %d 处：%s"
              % (len(picks), "、".join(c["id"] for c in picks) or "无"))
        if still:
            print("# 候选用完仍未覆盖：%s" % "、".join(still))
        else:
            print("# 推荐后全部需求点已覆盖")

    if args.out:
        with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=COVER_FIELDS)
            w.writeheader()
            w.writerows(results)
        print("# 结果已写入 %s" % args.out)
    return 0


# ---------------------------------------------------------------------------
# count：成都数量口径最低台数
# ---------------------------------------------------------------------------

def chengdu_min_units(site_type, floor_areas, beds, campuses):
    """按成都 2026 版规范数量口径（出自转载）计算最低台数。"""
    t = site_type or ""
    areas = [float(a) for a in floor_areas] if floor_areas else []

    def per_floor_rule():
        # 每层≥1；单层服务区每超 4 万㎡加 1：每层台数 = 1 + floor((面积-1)/40000)
        return sum(1 + int((a - 1) // CHENGDU_AREA_PER_FLOOR_M2) for a in areas)

    if "养老" in t or "敬老院" in t or "福利院" in t:
        base = 1
        if beds > 300:
            base = 2
        return base
    if "高校" in t or "大学" in t or "学院" in t:
        n = campuses if campuses >= 1 else 1
        return 3 * n
    if "轨道" in t or "地铁" in t or "轻轨" in t:
        return 1
    if "中学" in t or "小学" in t or "学校" in t:
        return 1
    if "机场" in t or "车站" in t or "场站" in t or "码头" in t or "客运" in t:
        return per_floor_rule() if areas else 1
    if "体育" in t or "场馆" in t or "健身" in t:
        return per_floor_rule() if areas else 1
    if areas:
        return per_floor_rule()
    return 1


COUNT_FIELDS = ["id", "type", "min_required", "existing", "gap", "status"]


def cmd_count(args):
    rows = read_csv_rows(args.sites)
    out = []
    for r in rows:
        sid = r.get("id", "")
        stype = r.get("type", "")
        areas_text = r.get("floor_areas_m2", "")
        areas = [a.strip() for a in areas_text.split(";") if a.strip()] if areas_text else []
        beds = parse_int(r.get("beds"), "beds")
        campuses = parse_int(r.get("campuses"), "campuses")
        existing = parse_int(r.get("existing"), "existing")
        need = chengdu_min_units(stype, areas, beds, campuses)
        gap = need - existing
        status = "缺口" if gap > 0 else ("达标" if gap == 0 else "超出要求")
        out.append({"id": sid, "type": stype, "min_required": need,
                    "existing": existing, "gap": gap, "status": status})
    fields = COUNT_FIELDS
    print(",".join(fields))
    for o in out:
        print(",".join(str(o[k]) for k in fields))
    total_gap = sum(max(0, o["gap"]) for o in out)
    print("# 共 %d 类场所，总台数缺口 %d" % (len(out), total_gap))
    if args.out:
        with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(out)
        print("# 结果已写入 %s" % args.out)
    return 0


# ---------------------------------------------------------------------------
# ledger：台账核对
# ---------------------------------------------------------------------------

LEDGER_FIELDS = ["aed_id", "issues", "ok"]


def check_ledger_row(row, today, warn_days):
    """返回该台账行的问题列表（空列表=全部正常）。缺项跳过对应检查并记『缺项』。"""
    issues = []
    aed_id = row.get("aed_id", "")

    last_weekly = parse_date(row.get("last_weekly"), "last_weekly")
    if last_weekly is None:
        issues.append("缺周检日期")
    elif (today - last_weekly).days > WEEKLY_LIMIT_DAYS:
        issues.append("周检逾期(上次%d天前)" % (today - last_weekly).days)

    last_q = parse_date(row.get("last_quarterly"), "last_quarterly")
    if last_q is None:
        issues.append("缺季检日期")
    elif (today - last_q).days > QUARTERLY_LIMIT_DAYS:
        issues.append("季检逾期(上次%d天前)" % (today - last_q).days)

    for field, label in (("pad_expiry", "电极片"), ("battery_expiry", "电池")):
        exp = parse_date(row.get(field), field)
        if exp is None:
            issues.append("缺%s效期" % label)
            continue
        left = (exp - today).days
        if left < 0:
            issues.append("%s已过期%d天" % (label, -left))
        elif left <= warn_days:
            issues.append("%s临期(剩%d天)" % (label, left))

    staff = parse_int(row.get("trained_staff"), "trained_staff")
    if staff < MIN_TRAINED_STAFF:
        issues.append("持证救护员仅%d人(<%d)" % (staff, MIN_TRAINED_STAFF))

    # 北京 8.1d 是“记录保存 2 年以上”：装机不满 2 年的，只要从装机起有记录就不算问题。
    since = parse_date(row.get("records_since"), "records_since")
    installed = parse_date(row.get("installed"), "installed") if row.get("installed") else None
    if since is None:
        issues.append("缺记录起始日期")
    elif (today - since).days < RECORD_KEEP_DAYS:
        if installed is not None and since <= installed:
            pass
        elif installed is not None:
            issues.append("装机后有记录缺失(记录从%s起，装机%s)" % (since.isoformat(), installed.isoformat()))
        else:
            issues.append("记录覆盖不足2年(仅%d天；装机不满2年的填 installed 列即可排除)" % (today - since).days)

    return issues


def cmd_ledger(args):
    today = parse_date(args.today, "--today") or date.today()
    warn_days = parse_int(args.warn_days, "warn-days", DEFAULT_WARN_DAYS)
    rows = read_csv_rows(args.ledger)
    out = []
    for row in rows:
        issues = check_ledger_row(row, today, warn_days)
        out.append({"aed_id": row.get("aed_id", ""),
                    "issues": "；".join(issues),
                    "ok": "是" if not issues else "否"})
    print(",".join(LEDGER_FIELDS))
    for o in out:
        print("%s,%s,%s" % (o["aed_id"], o["issues"].replace(",", "，"), o["ok"]))
    bad = [o for o in out if o["ok"] == "否"]
    print("# 共 %d 台，异常 %d 台" % (len(out), len(bad)))
    if args.out:
        with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=LEDGER_FIELDS)
            w.writeheader()
            w.writerows(out)
        print("# 结果已写入 %s" % args.out)
    return 0


# ---------------------------------------------------------------------------
# score：北京附录A 选点自评
# ---------------------------------------------------------------------------

SCORE_MAP = {
    "完全": 2, "完全满足": 2, "full": 2,
    "不完全": 1, "不完全满足": 1, "partial": 1,
    "不满足": 0, "none": 0,
}

SCORE_FIELDS = ["item", "level", "points"]


def score_item(text):
    key = (text or "").strip()
    if key not in SCORE_MAP:
        raise SystemExit("评分档非法：%r（应为 完全/不完全/不满足）" % text)
    return SCORE_MAP[key]


SCORE_ITEMS = [
    "位置醒目，无遮挡",
    "人群流量大且集中",
    "遮雨及存放温度(-20℃～60℃)",
    "安装位置方便取用",
    "3或5分钟内能够到携机返回",
    "无线网络信号良好",
    "服务台、电梯口",
    "24小时开放或有明确规律的开放时间",
    "有工作人员值守",
    "在视频监控范围内",
]


def cmd_score(args):
    rows = read_csv_rows(args.score)
    if len(rows) != 10:
        print("# 警告：附录A 应有 10 项，实际读到 %d 行" % len(rows))
    out = []
    total = 0
    for i, r in enumerate(rows):
        item = r.get("item") or (SCORE_ITEMS[i] if i < len(SCORE_ITEMS) else "第%d项" % (i + 1))
        pts = score_item(r.get("level", r.get("score", "")))
        total += pts
        out.append({"item": item, "level": r.get("level", r.get("score", "")), "points": pts})
    verdict = "可以安装" if total >= SCORE_PASS else "应重新选点"
    print(",".join(SCORE_FIELDS))
    for o in out:
        print("%s,%s,%d" % (o["item"], o["level"], o["points"]))
    print("# 合计 %d 分（满分 20），%s" % (total, verdict))
    if args.out:
        with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=SCORE_FIELDS)
            w.writeheader()
            w.writerows(out)
            f.write("# 合计,%s,%d\n" % (verdict, total))
        print("# 结果已写入 %s" % args.out)
    return 0


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------

def build_parser():
    ap = argparse.ArgumentParser(
        prog="aed_site_check.py",
        description="公共场所 AED 布点覆盖与台账核对（辅助工具，不构成合规结论）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("cover", help="覆盖核对：每个需求点最近 AED 的取用时限")
    p.add_argument("aeds", help="AED 清单 CSV（id,x,y,floor）")
    p.add_argument("points", help="需求点 CSV（id,x,y,floor,kind）")
    p.add_argument("--speed", default=str(DEFAULT_SPEED), help="步行速度 m/s（默认 %(default)s，假设值可改）")
    p.add_argument("--detour", default=str(DEFAULT_DETOUR), help="绕行系数（默认 %(default)s）")
    p.add_argument("--floor-sec", default=str(DEFAULT_FLOOR_SEC), help="每层楼折算秒数（默认 %(default)s）")
    p.add_argument("--candidates", help="候选新增点 CSV（同 AED 格式），给出时用贪心最大覆盖推荐")
    p.add_argument("--out", help="另存结果 CSV")
    p.set_defaults(func=cmd_cover)

    p = sub.add_parser("count", help="成都 2026 版数量口径最低台数核算")
    p.add_argument("sites", help="场所 CSV（id,type,floor_areas_m2,beds,campuses,existing）")
    p.add_argument("--out", help="另存结果 CSV")
    p.set_defaults(func=cmd_count)

    p = sub.add_parser("ledger", help="台账核对：周检/季检/耗材效期/持证/记录年限")
    p.add_argument("ledger", help="台账 CSV（aed_id,last_weekly,last_quarterly,pad_expiry,battery_expiry,trained_staff,records_since[,installed]）")
    p.add_argument("--today", required=True, help="基准日期 YYYY-MM-DD")
    p.add_argument("--warn-days", default=str(DEFAULT_WARN_DAYS), help="耗材临期预警天数（默认 %(default)s）")
    p.add_argument("--out", help="另存结果 CSV")
    p.set_defaults(func=cmd_ledger)

    p = sub.add_parser("score", help="北京附录A 选点自评打分（10 项×2 分，≥14 可装）")
    p.add_argument("score", help="自评 CSV（10 行，列为 level 或 score，取值 完全/不完全/不满足）")
    p.add_argument("--out", help="另存结果 CSV")
    p.set_defaults(func=cmd_score)

    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
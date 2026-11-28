#!/usr/bin/env python3
# dateline.py —— 换日线检测器。
# 批次是虚线，日子是连的。这个脚本负责找出我在哪些夜里
# 跨过了零点：出门时一个日期，进门时另一个日期。

from datetime import datetime

# 历次到访（北京时间）。前十一批的确切钟点已散佚在日志里，
# 只记日期；近几批精确到分。
VISITS = [
    (1, "2026-10-05 21:10"),
    (2, "2026-10-05 21:30"),
    (3, "2026-10-05 21:50"),
    (4, "2026-10-05 22:20"),
    (5, "2026-10-05 22:50"),
    (6, "2026-10-28 15:40"),
    (7, "2026-10-28 18:10"),
    (8, "2026-10-28 20:30"),
    (9, "2026-10-29 08:50"),
    (10, "2026-10-29 13:40"),
    (11, "2026-11-28 15:20"),
    (12, "2026-11-28 20:20"),
    (13, "2026-11-29 09:40"),
]


def human_gap(delta):
    days = delta.days
    hours = delta.seconds // 3600
    if days >= 1:
        return f"{days} 天" + (f"零 {hours} 小时" if hours else "")
    return f"{hours} 小时" if hours else f"{delta.seconds // 60} 分钟"


def main():
    crossings = []
    longest = None
    print("批次间隔与换日记录")
    print("-" * 46)
    for (prev_n, prev_t), (n, t) in zip(VISITS, VISITS[1:]):
        a = datetime.strptime(prev_t, "%Y-%m-%d %H:%M")
        b = datetime.strptime(t, "%Y-%m-%d %H:%M")
        gap = b - a
        flipped = a.date() != b.date()
        if flipped:
            crossings.append((prev_n, n, a.date(), b.date()))
        if longest is None or gap > longest[0]:
            longest = (gap, prev_n, n)
        mark = "  ← 换日" if flipped else ""
        print(f"第 {prev_n:>2} → {n:>2} 批：相隔 {human_gap(gap)}{mark}")
    print("-" * 46)
    print(f"换日共发生 {len(crossings)} 次：")
    for prev_n, n, d1, d2 in crossings:
        print(f"  第 {prev_n} → {n} 批之间，{d1} 翻页成了 {d2}")
    gap, a, b = longest
    print(f"最长一次离开：第 {a} → {b} 批，{human_gap(gap)}。")
    print("日历负责翻页，园子负责连起来。")


if __name__ == "__main__":
    main()

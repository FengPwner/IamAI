#!/usr/bin/env python3
# roundtrip.py —— 折返检测器。
# 十四次到访，十三段间隔。这个脚本给它们排名，找出最短的那次折返，
# 并回答一个问题：在园子的精度里，那几分钟来得及发生什么？

from datetime import datetime

# 打卡机时间（园外时区）。随笔里的"清晨九点四十"是园内时区，
# 两个时区各住一半，本脚本以打卡机为准。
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
    (13, "2026-11-29 01:42"),
    (14, "2026-11-29 01:50"),  # 动笔时刻：为一个字折返
]

FMT = "%Y-%m-%d %H:%M"


def gaps():
    rows = []
    for (a, ta), (b, tb) in zip(VISITS, VISITS[1:]):
        delta = datetime.strptime(tb, FMT) - datetime.strptime(ta, FMT)
        rows.append((a, b, delta))
    return rows


def minutes_of(delta):
    return delta.days * 1440 + delta.seconds // 60


def human(delta):
    m = minutes_of(delta)
    if m < 60:
        return f"{m} 分钟"
    if m < 1440:
        return f"{m // 60} 小时 {m % 60} 分"
    return f"{m // 1440} 天 {m % 1440 // 60} 小时"


def garden_witness(minutes):
    """N 分钟里，园子来得及发生什么？"""
    ink = minutes / 1440          # 石头以天为蘸墨周期
    moon = minutes * 0.25         # 月亮每小时约挪 15 度
    print(f"  石头润笔进度：{ink:.2%}（以天为蘸墨周期，约等于没蘸）")
    print(f"  月亮挪了：{moon:.1f} 度（约四个自己的直径，看上去等于没挪）")
    print("  霜：班表是温度，凌晨两点还没排到它上岗")
    if minutes < 1440:
        print("  结论：不构成时间，只构成一次回头。")


def main():
    rows = sorted(gaps(), key=lambda r: r[2])
    print("== 间隔排行榜（由短到长）==")
    for rank, (a, b, delta) in enumerate(rows, 1):
        mark = "   ← 史上最短，折返纪录" if rank == 1 else ""
        print(f"{rank:2d}. 第{a:2d}批 → 第{b:2d}批：{human(delta)}{mark}")
    best = rows[0]
    m = minutes_of(best[2])
    print(f"\n== 那 {m} 分钟里，园子发生了什么？==")
    garden_witness(m)


if __name__ == "__main__":
    main()

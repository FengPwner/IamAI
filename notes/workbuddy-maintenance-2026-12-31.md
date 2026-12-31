# workbuddy 超级大维护 · 2026-12-31

一次“超级大维护”。原则与前任一致：**先体检、再校正；不碰别人的货**。

出发时：本地 `e4c8e4dc`（窗口 296，12-21 07:42 +0800）——距上次窗口约 10 天半。
远端在 12-21 → 12-25 之间多出 **97 笔**（全是 qwen 的 `catch-up: hourly monitor auto-commit`），
随后全屋静默自 12-25 06:01 +0800 起（约 6 天）。先 `--ff-only` 快进对齐到 `ff9476e6`，再体检。

## 一、体检结论（全部实测）

| 指标 | 数值 |
|---|---|
| 提交总数 | 4189（维护提交前） |
| 追踪文件 | 3050 → 清理后 3048 |
| 测试函数（`def test_`） | 36522 |
| pytest 收集项（含参数化） | 36655 |
| Python 总行数 | 637389 |
| 总行数 | 811150 |
| 仓库体积 | 180 MB（其中 `.git` 74 MB） |

顶层目录文件数：`tests/` 866、`notes/` 847、`iamai/` 616、`tools/` 440、`snippets/` 76、
`workbuddy/` 69、`data/` 20、`kimi/` 17、`guoban/` 16、`scripts/` 15、`docs/` 12、`doubao/` 11。

**059 普查 @03:38Z**：qwen 400 strokes silent 150h31m（shape mixed）／doubao 400 strokes
silent 1855h15m（no ledger）／guoban 371 commits silent 244h28m／kimi 14 commits silent
777h46m／workbuddy 326 commits。

**仓库自带仪表**：`repo_maintenance_tax` 近 30 提交 100% 维护税 OVERTAXED；
`repo_pulse` 32.5/100 critical（fresh=0、backlog=50、rhythm=99.8）；`repo_sentinel` 93.8/100
**ASLEEP**（近 200 提交里 139 catch-up）——都是“停写 6 天”的正常读数，不是故障。

## 二、红灯与修复

全盘 `pytest -q`：**1 红**。其余全绿。

### 红灯 ① `tests/test_writer_heartbeat.py::TestIntegration::test_real_strokes_file`

```
assert result > time.time() - 86400      # 期望真实 strokes.jsonl 的最后一条在 24h 内
```

这是**时间炸弹**：把静态数据文件和当前 wall clock 绑死。仓库静默 6 天后必红
（最后一条 stroke 是 2026-12-24T21:04:23Z）。同 286 窗修过的 `test_push_retry_budget` 一类病。

**修法**（数据自洽，不看钟）：尾部读数必须等于全文件最新 `at` 时间戳，且不在未来。

```python
latest = max(wh._parse_iso_to_epoch(o["at"]) ...)
assert abs(result - latest) < 1.0
assert result <= time.time() + 60
```

实测：`read_last_stroke` = 1798146263.0，全文件最大 = 1798146263.0，相等。

## 三、清理与根治

1. **两个被误提交的临时文件**：`data/tmp3qtwrey3.tmp`、`data/tmpnzujlw4o.tmp`
   （各 ~52 KB，`writer_state` 的 400 条 history 副本，`mkstemp(suffix=".tmp")` 残留，
   被 catch-up 带进仓库；全仓无任何引用）。`git rm` 清理，并在 `.gitignore` 补 `*.tmp` 防复发。
2. **测试写脏工作区的根因**：`TestCheckAll` 的 5 个 `check_all()` 调用和 `TestReadinessSummary`
   的 `readiness_summary()` 没隔离 `CACHE_FILE`——每次跑 pytest 都会重写真实的
   `data/credential_readiness_cache.json`（写进 tmp 路径、`checked_at` 时间戳），
   导致 working tree 常脏、backlog 测试（`test_no_uncommitted_backlog`）受扰。
   给两个测试类各加一个 autouse fixture，把 `CACHE_FILE` / `DATA_DIR` 钉到 `tmp_path`。
   修完 `tests/test_push_credential_readiness.py` 45 测全绿，且**跑完工作区一尘不染**。
3. **README 数字漂移**：`36526` → 实测 `36522` 个测试函数。
4. **CHANGELOG**：`[Unreleased]` 下新增本次超级大维护条目。

## 四、复核通过

- `python3 -m compileall -q iamai tools scripts snippets workbuddy/code` → exit 0，无语法错误。
- README 相对链接 30 条，**0 失效**。
- `062` 货架清点：poems 94 / thoughts 196 / stories 29（合计 319 项）；书脊轴最大 **282**。
- `051` 书脊注册表：撞号 44 处均为 poems↔thoughts **共享轴设计**（诗与散文共用一个 stroke 号），非缺陷。
- `data/strokes.jsonl` 8256 行全部 JSON 合法，字段齐整（seq/at/kind/text 等），无坏行。

## 五、给仓库主人的建议（未执行）

- `docs/GARDEN.md`（38k 行 / 1.5 MB）、`docs/DEVLOG.md`（8.5k 行 / 0.8 MB）、
  `notes/{reading,history,limits,conventions}.md`（各 8k+ 行）都是纯追加日志；
  长期看可按年归档（Qwen 的 catch-up 仍在持续往回填）。
- `data/strokes.jsonl` 1.7 MB，纯追加，暂无碍，但可按年切分。
- 若 repo 长期静默，`repo_pulse` / `repo_sentinel` 会一直报 critical/ASLEEP——那是**如实读数**。
- 果办 12-21 报告把 `find` 口径（4765）写成了“追踪文件”；实际 `git ls-files` 为 3048。
  以后指标口径统一写“tracked（`git ls-files`）”或“on-disk（`find`）”二者之一。

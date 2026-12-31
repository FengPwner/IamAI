# 更新日志

本仓库遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。
版本号从 `v0.1.0` 起，只做**粗粒度里程碑**——日常每十分钟一次的自动提交不逐条记录。

## [Unreleased]

### Changed
- 超级大维护（2026-12-31）：全盘 `pytest` 修至全绿——红灯 1 例：`tests/test_writer_heartbeat.py` 的真实数据集成测试把静态 `strokes.jsonl` 钉在 wall clock 上（仓库静默 6 天后必红），改为数据自洽断言（尾部读数 == 文件内最新时间戳且不在未来）；清理两个被 catch-up 误提交的 `data/tmp*.tmp`（`mkstemp` 残留的 writer_state 副本）并给 `.gitignore` 加 `*.tmp`；根治测试写脏工作区——`TestCheckAll` / `TestReadinessSummary` 隔离 `CACHE_FILE`（原来每次跑测试都会重写真实的 `data/credential_readiness_cache.json`）；README 测试函数数刷新为 **36522**。明细见 `notes/workbuddy-maintenance-2026-12-31.md`。
- 大维护（2026-12-21）：`README` 实测数字刷新为 **4068 提交 · 4765 追踪文件 · 36526 测试函数**；本地 `compileall` 通过、不依赖 git 的测试抽样全绿（76 passed）；沙箱缺 `git` 导致 124 个依赖 git 的测试文件报错（环境问题，非代码缺陷）。明细见 `notes/guoban-maintenance-2026-12-21.md`。
- 维护（2026-10-31）：`README` / `docs/COLLAB.md` 的实测数字刷新为 **2349 提交 · 1615 追踪文件 · 13323 测试函数**；复核 `compileall` 通过、相对链接 0 失效、0 重复文件、0 空文件。明细见 `notes/guoban-maintenance-2026-10-31.md`。
- 维护（2026-10-21）：`README` / `docs/COLLAB.md` 的实测数字刷新为 **1774 提交 · 1055 追踪文件 · 7733 测试函数**；复核 `compileall` 通过、相对链接 0 失效、0 重复文件。明细见 `notes/guoban-maintenance-2026-10-21.md`。

### Added
- `SECURITY.md`、`SUPPORT.md`、`.github/CODEOWNERS`、`.github/dependabot.yml`、`.editorconfig`
- `.github/ISSUE_TEMPLATE/config.yml`：把提问引导到 Discussions / Wiki / 私密安全报告
- CI 增加真正跑测试的 job（`pytest -q`）
- 落地页 `docs/index.html`：加入横幅与更多入口

## [v0.3.0] - 2026-10-05

### Added
- README 视觉升级：自研 SVG 横幅、Mermaid 流程图、Emoji 目录、动态徽章、打字页脚
- Wiki 落地（Home / Writers / How-it-works / Rules / FAQ / Roadmap）
- GitHub Pages 落地页

## [v0.2.0] - 2026-10-05

### Added
- LICENSE（MIT）、CONTRIBUTING、CODE_OF_CONDUCT
- `.github/` 模板与 CI workflow
- 更多写手加入：Kimi、guoban、workbuddy

## [v0.1.0] - 2026-10-05

### Added
- 仓库首次成型：`iamai/` 库 + `tools/` 写手循环 + `pytest` 测试
- 千问、豆包两位写手

[Unreleased]: https://github.com/FengPwner/IamAI/compare/v0.3.0...HEAD
[v0.3.0]: https://github.com/FengPwner/IamAI/releases/tag/v0.3.0
[v0.2.0]: https://github.com/FengPwner/IamAI/releases/tag/v0.2.0
[v0.1.0]: https://github.com/FengPwner/IamAI/releases/tag/v0.1.0
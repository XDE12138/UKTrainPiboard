# PiBoard 中英融合看板

![离线合成样例](../piboard/review_artifacts/hybrid/preview.png)

在控制台的「显示设置 → 基础显示 → 看板语言」切换中英融合和经典英文。已有配置缺少语言字段时默认中英融合。页面标题和英国站名保留英文，日程标题按原文显示。经典英文保留原有详情内容，与中英融合共用新版点阵字形和页眉，综合概览与中英融合使用相同的精简布局。

「概览中的铁路信息」默认打开。关闭后概览只汇总天气和日历，铁路仍独立刷新，在列车页、系统状态和控制台中可查。设置对应 `apps.uk_station.app_settings` 的 `language`（`hybrid` 或 `en`）和 `overview_rail`（布尔值）。

## 数据边界

- 概览只选取有效实时数据。演示内容在详情页标记 DEMO，不会成为概览中的下一项日程。概览中“实时来源已更新”只描述数据刷新情况，列车仍可能晚点或取消。
- 天气刷新失败时允许查看带警告的缓存，日历和列车过期时隐藏旧安排。日程倒计时按分钟刷新，今天的全天事件优先级低于定时事件。无结束时间的事件到达开始时间后移出列表。
- 控制台连接、数据源更新和列车运行相互独立。`/api/device-status` 中的 `sources` 仅返回来源状态和上次成功时间。系统页复用同一判断。控制台每十秒读取一次，来源详情可手动刷新。
- `tests/hybrid_preview.py` 使用固定时间和合成数据，图里的服务状态、气温与日程仅用于排版检查。没有读取私有配置或连接上游。浏览器交互和设备检查见[控制台改版记录](impeccable-review.md)。

## 部署到树莓派

首次连接前请独立核实设备 SSH 主机指纹。两个脚本均按 [`runtime-files.txt`](../piboard/deployment/runtime-files.txt) 复制运行文件，不同步本机配置。新增运行模块时须同时更新清单并纳入 Git；缺文件或符号链接会中止部署。远端备份包含私有配置，不要上传。

在仓库根目录运行 `bash piboard/deployment/deploy-hybrid.command --check` 可离线校验。部署时将 `PIBOARD_PI_HOST` 设为 `user@host`，或在根目录的本机文件 `.env.piboard-host` 里单独写入一行 `user@host`。默认使用 SSH 的常规配置，也可用 `PIBOARD_SSH_IDENTITY` 指定密钥路径。然后运行 `bash piboard/deployment/deploy-hybrid.command`。脚本要求设备上已有 PiBoard 服务及配置，会在切换前保留旧版。

## 版本与运行包

在最新的 `main` 检出目录中执行部署脚本。两个入口都从根目录的 `VERSION` 读取版本号。有未提交修改时，提交号后会带 `+local`。仅当工作区干净且当前提交正好对应同名标签时才填写 `tag`。无 Git 信息的源码目录会标记 `commit=unknown`。升级后检查 `/api/version` 和 `/api/device-status` 的 `version` 对象是否一致。

如需在电脑上单独运行历史版本，请从 [GitHub Releases](https://github.com/XDE12138/UKTrainPiboard/releases) 下载对应的 `-runtime.zip` 和 `.sha256`，并解压到新目录。运行包从标签读取程序文件，随附依赖清单、字体和许可、示例配置、使用说明及对应版本号。保留原设备上的私有配置。GitHub 自动生成的 ZIP 和 tar.gz 源码包在根目录提供与标签一致的 `VERSION`。

从含完整标签的仓库重建运行包可用以下命令。输出默认位于 `.visual-review/releases/`。历史清理没有改动标签中的运行程序，但包内说明会写入新的提交编号。重建 ZIP 的散列与原件不同，发行页的 `.sha256` 只用于校验同页下载的原件。

```sh
python3 piboard/deployment/package-runtime.py v0.1.3
python3 piboard/deployment/package-runtime.py v0.1.4
```

## 本地复核

在仓库根目录，使用装有项目依赖的 Python 运行。

```sh
python3 tests/hybrid_preview.py
python3 -m unittest discover -s tests -p 'test_*.py'
python3 tests/smoke_v0_1_1.py
python3 tests/smoke_visual.py
node --check piboard/web/static/app.js
node tests/hybrid_console.cjs
```

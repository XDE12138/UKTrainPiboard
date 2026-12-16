# PiBoard 界面审查与改版记录

2026-12-16 · 基于本地中英融合开发版 · [Impeccable 4.13.16](https://github.com/pbakaus/impeccable)

## 改版效果

![桌面版控制台](../piboard/review_artifacts/impeccable/console-1440.png)

[桌面旧版](../piboard/review_artifacts/impeccable/before-1440.png) · [手机旧版](../piboard/review_artifacts/impeccable/before-390.png) · [手机新版](../piboard/review_artifacts/impeccable/console-390.png) · [原点阵概览](../piboard/review_artifacts/impeccable/before-overview.png) · [新版点阵概览](../piboard/review_artifacts/hybrid/overview.png)

## 审查结论

原版的主要问题是操作层级。切换页面会先保存表单，五个页面的设置同时展开，用户很难在手机上一眼找到想切换的页面。新版把切换、编辑、保存拆开，保留了原有五类内容和全部来源设置。390×844 的示例首页可直接看到五个切换入口。

下面是参考 Impeccable audit 量表的人工评分。每项满分 4 分，评分用于本轮设计取舍。检测器仅返回规则命中情况。

| 维度 | 原版 | 新版 | 判断依据 |
|---|---:|---:|---|
| 可访问性 | 3 | 3 | 保留键盘操作与错误提示，新增折叠状态、具名切换按钮。未做读屏器专项验收 |
| 性能 | 3 | 3 | 使用本地静态资源和原有刷新节奏。未测树莓派持续运行负载 |
| 主题 | 3 | 4 | 实体屏改为按琥珀、绿色或白色主题绘制高亮与分组，控制台统一色板 |
| 响应式 | 3 | 4 | 五档宽度、四个视图均无横向溢出，手机无需逐项掠过长表单 |
| 实现一致性 | 2 | 4 | 切换和表单提交分开，页面摘要、轮播和草稿均有回归测试 |
| 合计 | 14 | 18 | 改版时的界面复核评分，真机结果见下文 |

## 发现与处理

共 5 项，P0 为 0 项，P1 为 1 项，P2 为 3 项，P3 为 1 项。以下定位使用函数或选择器，方便在重排文件后查找。

| 优先级 | 位置与影响 | 处理及复核 |
|---|---|---|
| P1 | `app.js / setCurrentPage` 在切换前调用保存，可能意外提交草稿或因刷新失败而无法切换 | 按 harden 拆开写入。切换使用已保存配置，切回概览时只按需写入预设。测试拦截并检查了自定义切换的请求 |
| P2 | `renderPageCards` 常驻五份表单，切换入口跨越多屏 | 按 distill 改成单列表和内联编辑，摘要只展示已保存内容。草稿留在当前网页，关闭或重载网页会丢失未保存输入 |
| P2 | `renderDisplaySummary` 的当前内容跟其他参数同等醒目，单页与低功耗轮播同时出现 | 按 clarify 先显示运行模式，再给出间隔、语言和方向。底部保留来源状态 |
| P2 | `board/presentation.py / overview` 用空行分组，占用半屏的分页空间。页眉英文灯点较细 | 按 layout 改用分组标题，垂直居中标题组合，页眉增大亮点并保留至少三像素字间净空 |
| P3 | 检测器在原导航 `.nav-item.active` 命中一次 side-tab | 按 polish 使用水平导航与下划线，小屏使用底部导航，保留当前页语义 |

## 验证与边界

- 由项目的内存测试服务提供样例。Chrome 在 1440、1024、768、390、320 像素宽度下分别检查控制、数据源、状态、设置。覆盖五份编辑器、五份来源表单、轮播设置、键盘焦点、错误保留、断连重试入口与减弱动效。
- Impeccable 静态扫描不能解析 Flask 模板的动态样式表路径，另对渲染后的首页执行 1440×900 与 390×844 两次检测，均返回空列表。此结果只表示未命中所运行的规则。
- 52 项 Python 测试、两组冒烟测试、JavaScript 语法与控制台测试通过。生成 73 份离线渲染样例与对照图，另更新中英融合样例。部署脚本的本地 `--check` 校验已包括新 CSS 与 SVG。
- 本轮浏览器交互测试使用隔离服务。下列实机检查单独进行。

## 树莓派部署复核

2026-12-16 部署到 Raspberry Pi Zero 2 W。运行服务已启用，HDMI 输出为 1024×600、60 Hz。局域网控制台通过 1440、390 和 320 像素宽度的四视图检查，WebSocket 已连接。部署检查时天气、日历和列车来源均返回 LIVE。来源状态只代表本次检查。

2026-12-17 逐文件比对了标签 `v0.1.4` 与设备的 74 个运行文件，清单摘要前缀为 `4c5e9d51eb46`。备份并更正设备上的版本记录后，两个版本接口均返回 `v0.1.4` 和提交 `2ce80fc`。服务进程号及配置校验值保持不变。未做长期功耗和不同观看距离下的光学测量。

## 本地复现

依赖安装完整后，从仓库根目录运行 `python3 tests/visual_review.py --serve --port 8188`。在另一个终端运行以下命令。浏览器交互测试会写入样例服务器的内存状态，仅用于本地隔离服务。

```sh
node tests/console_visual.cjs --base http://127.0.0.1:8188 --out-dir .visual-review/recheck
python3 tests/hybrid_preview.py
python3 tests/visual_review.py --out-dir .visual-review/recheck/boards
python3 -m unittest discover -s tests -p 'test_*.py'
python3 tests/smoke_v0_1_1.py
python3 tests/smoke_visual.py
node --check piboard/web/static/app.js
node tests/hybrid_console.cjs
bash piboard/deployment/deploy-hybrid.command --check
```

## 本地恢复

改版前后两份快照位于本机仓库的 `.visual-review/impeccable-20261216/`，不随 Git 分发。包含改版前已有的未提交源码，排除忽略项、私有运行配置和 Git 历史。恢复时先校验，再解压到独立目录，按需对照 `changes.txt` 取回旧文件。

```sh
cd .visual-review/impeccable-20261216
shasum -a 256 -c SHA256SUMS
mkdir -p restored
tar -xzf before.tar.gz -C restored
```

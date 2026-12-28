# PiBoard | 技术指南 / Technical Guide

树莓派 Zero 2W 上的轻量级个人信息显示系统。

将任意内容（列车时刻、天气、日程、自定义文字）以**英国火车站 LED 点阵报站大屏**的视觉风格呈现在屏幕上，并通过局域网 Web 控制台实时管理。

PiBoard is a lightweight information display for the Raspberry Pi Zero 2W, inspired by British railway LED departure boards. It shows rail updates, weather, calendar events and custom text, managed through a web console on your local network.

本文为中文详细技术指南；中英双语项目介绍、运行与部署说明见 [项目首页 / Bilingual README](../README.md)。

This detailed technical guide is in Chinese. For a bilingual introduction, setup instructions and deployment notes, see the [main README](../README.md#english).

---

## 目录

- [项目背景](#项目背景)
- [当前版本与验收状态](#当前版本与验收状态)
- [系统架构](#系统架构)
- [目录结构](#目录结构)
- [快速开始](#快速开始)
- [启动参数](#启动参数)
- [内置 Provider 说明](#内置-provider-说明)
- [布局系统](#布局系统)
- [Web 控制台](#web-控制台)
- [已完成内容](#已完成内容)
- [TODO](#todo)
- [已知问题](#已知问题)
- [可改进内容](#可改进内容)
- [注意事项](#注意事项)
- [性能指标](#性能指标)
- [如何新增 Provider](#如何新增-provider)
- [部署到树莓派](#部署到树莓派)

---

## 项目背景

**硬件**：树莓派 Zero 2W（ARMv8 四核 1GHz，512MB RAM）+ 7 寸屏幕

**核心问题**：Zero 2W 资源有限，本项目绕开桌面环境，直接使用 pygame SDL2 kmsdrm 后端渲染，以低静止占用为目标；性能目标不代表当前版本已达标。

**视觉定位**：完全还原英国火车站 LED 点阵报站屏风格——自定义 5×7 / 7×9 点阵字体，页眉使用 3×3 方灯，其余字号使用圆灯，背景 #080808，琥珀色主光 #FF9500，暗点 #1C1000。车站大屏风格是系统内置的第一套「主题」，未来可扩展更多主题。

**控制方式**：手机或电脑在局域网内访问 Web 控制台（Flask + WebSocket），无需连接键盘鼠标到 Pi。

---

## 当前版本与验收状态

- 当前正式版本为 [v0.1.4](https://github.com/XDE12138/UKTrainPiboard/releases/tag/v0.1.4)。[v0.1.3](../docs/hybrid-display.md) 引入中英融合显示，v0.1.4 更新了[控制台和点阵屏](../docs/impeccable-review.md)。
- 两版的 GitHub 源码包和运行包均包含与标签一致的 `VERSION`。直接运行可下载 `-runtime.zip`，升级现有设备请使用最新 `main` 的部署脚本。
- Web 控制台端口固定为 `8080`，验收检查以 `/api/state` 和 `/api/device-status` 为主。
- 当前 MVP 是低功耗展示版：`single/mock + cycle`，默认轮换 `overview/train/weather/calendar`，动画关闭。
- 运行版本可通过 `/api/version` 和 `/api/device-status.version` 回读；Pi 同步脚本会生成 `BUILD_INFO`。
- 天气无 API Key 时走 Open-Meteo live path；可在控制台选择自动定位或手动城市。
- Train 默认演示模式会显示 `DEMO`。个人非商用可在控制台选择 Trainiac，异常时自动尝试 Huxley2。
- Calendar 无 iCal URL 时展示演示日程。私人订阅不会打进运行包。
- 亮度滑杆已通过 host-level dimming overlay 生效，持久化字段是 `device_settings.brightness`，范围 `0.1-1.0`。
- v0.1.1 验收记录见 `../docs/v0.1.1.md`；v0.1-demo 历史记录见 `../docs/v0.1-demo.md`。
- `data/state.json` 是本机私有运行态，不能提交；公开示例配置是 `data/state.example.json`。

---

## 系统架构

```
┌─────────────────────────────────────────────────┐
│            点阵渲染引擎（固定，不变）              │
│         dot_font.py / board_renderer.py          │
└─────────────────┬───────────────────────────────┘
                  │ 只认识 BoardContent 数据结构
┌─────────────────┴───────────────────────────────┐
│           ContentProvider 抽象接口               │
└──────┬──────────┬──────────┬────────────────────┘
       │          │          │          │
  列车时刻      天气预报    个人日程    自定义文本
TrainProvider WeatherProvider CalendarProvider CustomProvider
```

**渲染与内容完全解耦**：
- 渲染层永远不知道内容从哪里来
- 内容层永远不知道自己怎么被画出来
- 新增一种内容 = 新建一个 Provider 文件，零改动渲染代码

**线程模型**：
```
主线程（pygame 渲染）
  └── 读取 app_state（只读）

Flask 服务线程（daemon）
  └── HTTP / WebSocket 请求线程，读写 app_state（RLock 保护）

DataFetcher 线程（daemon）
  └── ThreadPoolExecutor(max_workers=2)
      └── 调用各 Provider.fetch()（后台）
```

---

## 目录结构

```
piboard/
├── main.py                    # 入口：解析参数、初始化、启动各子系统
├── config.py                  # 全局配置（分辨率、颜色、动画参数等）
├── state.py                   # 线程安全全局状态单例（含持久化）
├── renderer.py                # pygame 主渲染循环（dirty flag 帧控制）
│
├── board/
│   ├── content.py             # ★ BoardContent / BoardRow 数据契约
│   ├── dot_font.py            # ★ 5×7 / 7×9 点阵字体引擎（含 Surface 缓存）
│   ├── board_renderer.py      # ★ 把 BoardContent 画到 pygame Surface
│   └── animations.py         # 跑马灯、翻页、板面切换动画
│
├── providers/
│   ├── base.py                # BaseProvider 抽象基类
│   ├── mock.py                # Mock Provider（内置3个预设，无需API）
│   ├── train.py               # 旧版铁路接口和 TransportAPI
│   ├── train_bridge.py        # 演示、Trainiac、Huxley2、TransportAPI
│   ├── weather.py             # 天气（默认 Open-Meteo，可选 OpenWeatherMap）
│   ├── calendar_provider.py   # 日程（支持 mock/iCal URL）
│   └── custom.py              # 自定义文本（Web 端直接编辑）
│
├── layouts/
│   ├── base.py                # Layout 抽象基类
│   ├── single.py              # 单板全屏
│   ├── dual.py                # 双板（横屏左右 / 竖屏上下，自动感知）
│   └── carousel.py            # 多板轮播（默认10秒切换）
│
├── web/
│   ├── server.py              # Flask + flask-sock，全部 REST API + WebSocket
│   ├── templates/index.html   # Web 控制台（Dashboard 风格，响应式）
│   └── static/app.js          # 前端逻辑（Vanilla JS，无框架）
│
├── data/
│   └── fetcher.py             # 后台数据拉取调度器
│
├── preview_font.py            # 开发工具：点阵字体可视化预览
├── preview_board.py           # 开发工具：板面渲染效果预览
├── requirements.txt
├── install.sh                 # 一键安装脚本（在 Pi 上运行）
└── piboard.service            # systemd 服务文件
```

---

## 快速开始

### 开发机（Mac / Linux 桌面）

```bash
# 进入应用目录
cd piboard

# 建议 Python 3.11 或 3.12
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt

# 窗口模式（无需 Pi）
python3 main.py --window

# 预览点阵字体效果
python3 preview_font.py

# 预览板面渲染效果（SPACE 键切换预设）
python3 preview_board.py
```

启动后在浏览器访问 `http://localhost:8080` 打开 Web 控制台。

### 树莓派 Pi

```bash
git clone https://github.com/XDE12138/UKTrainPiboard.git "$HOME/CC-UK-TR"
cd "$HOME/CC-UK-TR/piboard"
chmod +x install.sh && ./install.sh
sudo systemctl start piboard
```

---

## 启动参数

| 参数 | 说明 |
|------|------|
| `--window` | 窗口模式（开发调试，不需要 Pi） |
| `--mock` | 兼容保留参数；当前不改变 Provider 行为 |
| `--portrait` | 竖屏模式（默认 600×1024）；**仅影响本次启动，不写入持久化状态**。长期改方向请用 Web 控制台 |
| `--display-rotate <0/90/180/270>` | direct kmsdrm 场景下旋转物理输出；v0.1-demo Pi 使用 `90` |
| `--provider <id>` | 指定启动后显示的 Provider（会持久化到 state.json） |
| `--layout <id>` | 指定启动布局（single / dual / carousel）（会持久化到 state.json） |
| `--width <px>` | 自定义屏幕宽度（仅影响本次启动） |
| `--height <px>` | 自定义屏幕高度（仅影响本次启动） |

**启动尺寸 precedence**（高→低）：`--width/--height` > `--portrait` > 持久化 `device_settings.orientation` > 默认 landscape。

示例：

```bash
# 竖屏双板 Mock 演示
python3 main.py --window --layout dual --portrait

# 横屏轮播，显示天气 Provider
python3 main.py --window --provider weather --layout carousel

# 自定义分辨率
python3 main.py --window --width 800 --height 480
```

---

## 内置 Provider 说明

### Mock（`mock`）
内置概览、火车、天气、日程预设，按时间轮换。**无需任何 API Key**，是默认的开发调试 Provider。mock/demo 内容必须按 demo 或 mock 标注，不能作为 live 数据宣传。

### 列车时刻（`train`）
| 配置项 | 说明 |
|--------|------|
| `station_crs` | 出发站 CRS 代码（如 `KGX` = King's Cross） |
| `destination_crs` | 目的地 CRS（可选，留空显示所有方向） |
| `data_source` | `mock`（默认演示）/ `trainiac`（个人非商用）/ `huxley2` / `transportapi` |
| `huxley2_base_url` | Huxley2 兼容 endpoint；默认 `https://national-rail-api.davwheat.dev` |
| `api_key` | transportapi 模式需要 |

在「数据源 → 列车数据」中输入三位出发站代码，选择 **Trainiac** 后保存并刷新。无需 API Key。此选项会把出发站和可选的途经站代码发给 Trainiac，失败时发给所配置的 Huxley2 服务。仅限个人非商业使用，不保证可用性；参阅 [Trainiac 条款及限额](https://github.com/trainiac-hq/docs#terms-of-use)。旧配置不会自动改源。选择 `huxley2` 只访问指定地址，不再内置 Azure 二次请求。

- 正常每分钟刷新；连续失败的端点独立冷却 1、2、5、15 分钟，并遵循更长的 `Retry-After`。手动刷新不会绕过冷却。备用成功后，主源可用时优先切回。两者可能依赖相同的铁路上游，不保证互相兜底。
- 车次按英国当地时间显示。`BUS` /「替代巴士」不是火车站台。Trainiac、Huxley2 给出的预计出发分钟已过，就不再列为下一班；晚点至未来的车次仍保留。刷新失败立即标明过期；正常刷新允许短暂网络延迟，快照满 70 秒也转过期。总览不显示过期车次，详情只保留计划时刻和原取消提示，满 120 秒撤下。换站或切源即清空旧缓存。
- 控制台状态栏显示上次成功时间、实际来源、备用及故障提示。`/api/device-status` 保留 `sources` 原格式，另有 `rail`：`source` 与 `fallback` 标识上次成功的来源及是否为备用；`error` 表示主源错误，主备均失败时另有 `fallback_error`。`retry_after` 为最早可用端点的剩余冷却秒数，不是精确刷新倒计时。诊断不含地址、密钥或车次。

### 天气（`weather`）

无 `api_key` 时默认使用 Open-Meteo：手动城市模式会先做 Open-Meteo geocoding，自动位置模式使用 Web 控制台保存的经纬度。有 OpenWeatherMap API Key 时保留旧 OpenWeatherMap 路径。

| 配置项 | 说明 |
|--------|------|
| `city` | 城市名（如 `London`、`Beijing`） |
| `location_mode` | `auto` / `manual` |
| `api_key` | 可选 OpenWeatherMap API Key；未设置或清除后使用 Open-Meteo |
| `units` | `metric`（摄氏度）/ `imperial`（华氏度） |

### 日程（`calendar`）
| 配置项 | 说明 |
|--------|------|
| `ical_url` | iCal 订阅链接（Google/Apple Calendar 均支持） |
| `lookahead_days` | 显示未来几天（默认 3） |

未配置 `ical_url` 时显示 mock/demo 日程。v0.1.1 没有提交或使用任何私有 iCal URL，也不声明 Calendar live 已验收。

### 自定义文本（`custom`）
所有字段直接在 Web 控制台编辑，无任何网络请求。支持自定义 header、title、subtitle、内容行、footer、状态文字、跑马灯。

---

## 布局系统

| 布局 | 说明 | Slot 数 |
|------|------|---------|
| `single` | 单板全屏 | 1 |
| `dual` | 双板（横屏左右/竖屏上下，自动感知） | 2 |
| `carousel` | 多板轮播，默认每 10 秒切换 | 最多 3 |

Dual 布局的方向感知基于 `is_portrait(w, h)`（`h > w` 即为竖屏），无需手动配置。

---

## Web 控制台

访问 `http://<Pi的IP>:8080`

仅限可信局域网：没有登录保护，HTTP 不加密。能访问控制台的人仍能查看位置、站点和自定义内容，或更改设备设置。不要公开代理控制台或转发端口，不要把含凭据的 URL 填入普通地址栏。只使用可信的订阅和铁路服务。

`main` 的 API 密钥、iCal 链接和 Huxley2 地址只写不读。留空并保存保留原值；输入新值替换，勾选「保存时清除」再保存才会删除。清除 Huxley2 地址后使用环境变量或默认服务。升级时关闭旧控制台标签页并重新打开。REST 与 WebSocket 均省略敏感配置；`/api/sources`、`/api/providers` 的 `secret_fields` 只说明哪些字段已有值。程序接入时省略字段即保留，显式传空字符串即清除。备份请安全保存本地 `data/state.json`，不要用接口响应覆盖它；该文件含明文私有配置，下一次成功写入后权限为 `0600`。

- **看板控制** 提供五个页面入口。「切换」使用已保存的配置。「编辑」展开表单并保留本页会话的草稿。重载网页前请先保存。
- **数据源** 管理来源配置，可单独刷新。更新状态和列车准点状态分开显示。
- **设备状态** 显示主机运行状态、来源状态、亮度与语言。WebSocket 断线后自动重连。
- **显示设置**（手机为「设置」）→ **基础显示 → 亮度**：10%–100%，每档 5%，自动保存并立即生效。这是软件压暗，不调节硬件背光。方向修改后需要重启看板。选择布局和槽位后点击「应用布局」。

### API 端点

```
GET  /api/version                 # 版本、提交、标签和部署来源
GET  /api/device-status           # 设备和各数据源的运行状态
GET  /api/state                   # 控制台状态，不含已保存的密钥和订阅链接
GET  /api/sources                 # 来源 schema、可编辑配置及 secret_fields
GET  /api/providers               # 已注册 Provider 列表及 schema
POST /api/layout                  # { "layout": "dual", "slots": ["train", "weather"] }
POST /api/provider/<id>/config    # 更新 Provider 配置
POST /api/provider/<id>/refresh   # 强制立即刷新数据
POST /api/settings                # { "brightness": 0.8, "color_theme": "green" }
POST /api/orientation             # { "orientation": "portrait" }（重启生效）
WS   /ws                          # 双向实时通信
```

---

## 已完成内容

### 核心渲染
- [x] `BoardContent` / `BoardRow` 数据契约
- [x] 5×7 + 7×9 完整 ASCII 点阵字体（手工 bitmap，含圆点渲染 + 高光 + 暗点）
- [x] 板面布局渲染器（header / title / rows / footer / ticker 五区域，百分比分配）
- [x] 字符 Surface 缓存（按 char+size+color 为 key，避免重复渲染）
- [x] 跑马灯动画（基于时间戳，无 sleep）
- [x] 内容行自动翻页（超出显示区时 ease-in-out 上滑）
- [x] 板面切换过渡动画（旧内容上滑淡出，新内容从下淡入）
- [x] dirty flag 帧率控制（静止 1fps，动画/变更时 30fps）

### 布局系统
- [x] Single 全屏布局
- [x] Dual 双板布局（横屏左右 / 竖屏上下自动感知）
- [x] Carousel 轮播布局（最多 3 个 Slot，10秒切换）

### Provider 系统
- [x] `BaseProvider` 抽象基类（含 schema / fetch / cache 机制）
- [x] Mock Provider（4 个完整预设：概览/火车/天气/日程）
- [x] Train Provider（演示、Trainiac 及 Huxley2 主备、TransportAPI 兼容路径）
- [x] Weather Provider（默认 Open-Meteo 已验收 + 可选 OpenWeatherMap）
- [x] Calendar Provider（mock 已验收；iCal live 需要安全测试源，v0.1.1 未声明已验收）
- [x] Custom Provider（Web 端直接编辑内容）

### 系统基础设施
- [x] 线程安全全局状态单例（`state.py`，RLock 保护）
- [x] 状态持久化（`data/state.json`，重启恢复）
- [x] 后台数据调度器（`ThreadPoolExecutor(max_workers=2)`，失败保留缓存）
- [x] 颜色主题系统（Amber / Green / White）
- [x] 亮度 overlay（`device_settings.brightness`，0.1-1.0）
- [x] Pi direct kmsdrm 竖屏验收（`--portrait --display-rotate 90`）

### Web 控制台
- [x] 控制台四个视图（看板控制 / 数据源 / 设备状态 / 显示设置）
- [x] 桌面顶部导航栏 + 手机底部导航栏（响应式自动切换）
- [x] 布局选择 + Slot 绑定 + 一键应用
- [x] Provider 配置表单（按 schema 自动生成）
- [x] 点阵列车状态区与可展开的页面列表
- [x] 自定义 Provider 行编辑器（动态增删行）
- [x] 全局设置（亮度、主题、动画、屏幕方向）
- [x] WebSocket 实时双向通信 + 断线自动重连

### 部署
- [x] `--window` 开发机调试模式
- [x] `--portrait` 竖屏模式（600×1024）
- [x] systemd 服务文件
- [x] 一键安装脚本（`install.sh`）
- [x] Pi runtime 版本 marker（部署时生成 `BUILD_INFO`，API 暴露 `/api/version`）

---

## TODO

### 高优先级

- [ ] **Train live 长期稳定性** — 观察多日刷新和真实上游中断后的恢复；模拟故障测试不等于服务可用性保证。
- [ ] **Calendar iCal 公开测试源** — 使用不含个人日程的测试订阅验证 live path。
- [ ] **Provider 刷新状态指示** — Web 端显示各 Provider 最后成功/失败时间。

### 中优先级

- [ ] **横竖屏运行时切换** — 当前需重启 main.py；目标是 Web 端点击后自动重启（可用 `os.execv` 重启进程）。

### 低优先级

- [ ] **更多布局** — 三板（左1+右2）、PiP（画中画）等
- [ ] **中文字符完整视觉审查** — 当前通过随附字体转点阵回退；已抽查混排与字距，未逐字验收整个字库
- [ ] **插件式 Provider 发现** — 扫描 providers/ 目录自动注册，无需修改 config.py
- [ ] **多屏输出** — 通过 pygame 多窗口或 SDL 多显示器支持
- [ ] **状态 WebSocket 推送频率** — 目前仅事件触发推送，可增加定期心跳 + 内容摘要推送

---

## 已知问题

| 问题 | 影响 | 临时方案 |
|------|------|---------|
| **macOS 端口 5000 冲突** | AirPlay 接收器占用 5000 端口，导致 403 | 已改为 8080；或关闭「AirPlay 接收器」 |
| **竖屏运行时不可切换** | `pygame.display.set_mode()` 只能在启动时设置尺寸 | 在 Web 控制台 Settings 页修改 orientation，重启后按 `device_settings.orientation` 自动恢复。`--portrait` 仅用于一次性临时调试，不是长期方案 |
| **字体覆盖限制** | 原生 bitmap 以 ASCII 和 `°` 为主，其他字符使用随附字体回退 | 常用中英混排已抽查，不能保证所有 Unicode 字形和组合字符 |
| **Carousel 第一次切换无过渡** | `_prev_surf` 首次为 None | 低影响，仅首次切换无动画 |
| **铁路上游不可用** | 实时接口可能超时或报错 | 标明等待、失败或过期，按配置的刷新周期重试 |
| **写入接口与多端冲突** | 已补结构、类型、枚举校验；多端同时保存仍可能覆盖 | 仅限受信任局域网，优先单一控制端；不是完整权限/业务校验系统 |
| **日历与可选天气路径** | 重复/跨日事件未完整展开，OWM 概览契约不一致 | 不宣称完整 iCal/OWM 验收；默认天气优先使用 Open-Meteo |
| **state.json 并发写入** | ~~多个事件同时触发 save() 可能竞争~~ | Task 10 已修复：串行化（persist_lock）+ 临时文件原子替换（os.replace），文件不会出现半写状态 |

---

## 可改进内容

### 渲染质量

- **抗锯齿圆点** — 当前使用 `pygame.draw.circle`（无抗锯齿），可改用 pre-rendered 的 AA 圆点 Surface 进一步提升视觉质量
- **发光效果** — 亮点目前有两层圆（主色 + 高光），可增加高斯模糊模拟真实 LED 光晕（但会增加 CPU 开销，需评估）
- **字体紧排** — 当前字符等宽排列，可实现按字符宽度紧排（proportional）减少空白

### 内容扩展

- **股票/加密货币 Provider** — 实时价格看板
- **系统状态 Provider** — Pi CPU 温度、负载、内存
- **RSS/新闻 Provider** — 头条新闻跑马灯
- **时钟 Provider** — 大号数字时钟（利用 XLARGE 字号）
- **倒计时 Provider** — 距重要日期倒计时

### 工程改进

- **Provider 热加载** — 修改 Provider 文件后无需重启（`importlib.reload`）
- **配置 Schema 版本控制** — 防止升级后 state.json 字段不兼容
- **日志分级输出** — 当前全部输出到 stdout，可加文件日志轮转
- **回归测试扩展** — 已有 unittest、smoke 和离线浏览器检查；继续补写入校验、日历语义及长期硬件运行测试，不引入额外测试框架
- **Docker 开发环境** — 提供带 SDL 的开发容器，消除开发机环境差异

### Web 控制台

- **拖拽排序 Slot** — 直观调整 Carousel 轮播顺序
- **暗/亮主题切换** — 控制台本身支持 light mode
- **Provider 在线状态指示** — 显示最后成功/失败时间、数据新鲜度
- **键盘快捷键** — `L` 切换布局，`R` 刷新，`S` 保存

---

## 注意事项

### 硬件限制（Zero 2W 必须遵守）

1. **并发请求上限 2 个** — `DataFetcher` 中 `ThreadPoolExecutor(max_workers=2)` 不要调高，否则 Zero 2W 会过载
2. **内存目标 < 80MB** — 不要在主线程缓存大量 Surface；字体缓存按需增长，极端情况可调用 `dot_font.clear_cache()` 释放
3. **不要在主线程做网络请求** — 所有 Provider.fetch() 必须在后台线程（DataFetcher）中调用
4. **不要在 Provider.fetch() 中调用 pygame API** — pygame 不是线程安全的

### kmsdrm 后端（Pi 上运行）

- 必须在 `/boot/firmware/config.txt`（或 `/boot/config.txt`）中启用 `dtoverlay=vc4-kms-v3d`，否则 SDL kmsdrm 无法初始化
- 设置 `gpu_mem=64` 为 GPU 分配足够显存
- 若出现黑屏，检查 `/dev/dri/card0` 是否存在，确认用户在 `video` 和 `render` 组中

### 开发机调试

- 始终使用 `--window` 参数，不要设置 `SDL_VIDEODRIVER=kmsdrm`（macOS/Linux 桌面不支持）
- macOS 上 port 5000 被 AirPlay 占用，使用 8080（已配置）
- conda 环境需单独 `pip install pygame`，系统 Python 的 pygame 不会自动继承

### 状态管理

- `state.py` 是单例，多线程共享，修改时务必通过其公开方法（`set_layout`、`update_settings` 等），不要直接访问 `_state` 字典
- **Task 10 后**：Web 控制台的任何修改（orientation、layout、source config、app settings、current app）都会在修改后立即写盘（串行化 + 原子替换），不依赖程序正常退出。进程被 `kill -9` 也不会丢失已提交的变更
- 屏幕方向由 `device_settings.orientation` 管理，重启后自动按持久化值恢复。`--portrait` 只是本次启动的临时覆盖
- 若配置损坏，删除 `data/state.json` 重置为默认值

---

## 性能指标

以下为设计目标，不是本候选版的硬件验收结果。历史记录中 RSS 约 119 MiB，未达到 <80MB 目标；最新整合版仍需测量 CPU、内存及长时间运行。

| 指标 | 目标 | 当前实现方案 |
|------|------|------------|
| 静止画面 CPU | < 3% | dirty flag 降至 1fps |
| 动画运行 CPU | < 25% | 30fps，字体 Surface 缓存 |
| 总内存占用 | < 80MB | 按需缓存，无预加载 |
| 启动时间 | < 5秒 | 延迟 Provider 首次 fetch |
| 后台并发请求 | 最多 2 个 | `ThreadPoolExecutor(max_workers=2)` |

---

## 如何新增 Provider

只需三步；无需修改渲染器，但需要在 `main.py` 注册新 Provider：

**第一步**：新建 `providers/my_provider.py`

```python
from providers.base import BaseProvider
from board.content import BoardContent, BoardRow

class MyProvider(BaseProvider):
    provider_id = "my_provider"
    display_name = "我的内容"
    default_refresh_interval = 300

    def get_config_schema(self):
        return {
            "my_param": {"type": "string", "label": "参数", "default": "hello"}
        }

    def fetch(self) -> BoardContent:
        param = self.config.get("my_param", "hello")
        return BoardContent(
            header_left="12:00",
            header_right="My Board",
            title=param,
            rows=[BoardRow("Item 1", "Value 1")],
            footer="My Provider",
            status_text="OK",
            status_color="green",
            provider_id=self.provider_id,
        )
```

**第二步**：在 `main.py` 的 `build_providers()` 函数中添加一行：

```python
from providers.my_provider import MyProvider
# ...在 providers 字典中加入：
# MyProvider 会自动出现在 Web 控制台
```

**第三步**：重启 PiBoard，Web 控制台 Content 页自动出现新 Provider。

---

## 部署到树莓派

已有服务请先看[保留配置的升级步骤](../docs/hybrid-display.md#部署到树莓派)。下列安装命令仅用于新设备，需系统 Python 3.10 以上，建议 3.11 或 3.12。以普通用户运行，脚本会安装系统依赖、在仓库根目录创建 `.venv` 并注册服务。同步脚本不升级设备上的依赖，已有设备应单独核对服务解释器和依赖版本。

```bash
# 1. 在 Pi 上克隆代码
git clone https://github.com/XDE12138/UKTrainPiboard.git "$HOME/CC-UK-TR"

# 2. 运行安装脚本（自动配置 GPU、安装依赖、注册服务）
cd "$HOME/CC-UK-TR/piboard"
chmod +x install.sh
./install.sh

# 3. 启动服务
sudo systemctl start piboard

# 4. 查看日志
sudo journalctl -u piboard -f

# 5. 从手机/电脑访问控制台
# http://<Pi的IP>:8080
```

v0.1-demo 的 Pi service 针对当前竖装 7 寸屏固定使用 `--portrait --display-rotate 90`。若换屏或安装方向相反，只改 `--display-rotate` 为 `270`，再 reload/restart service。

```ini
ExecStart=/usr/bin/python3 /home/<pi-user>/CC-UK-TR/piboard/main.py --portrait --display-rotate 90
Environment=SDL_VIDEODRIVER=kmsdrm
Environment=SDL_AUDIODRIVER=dummy
```

若需临时调试竖屏，可在 shell 中一次性运行：

```bash
sudo systemctl stop piboard
python3 /home/<pi-user>/CC-UK-TR/piboard/main.py --portrait --display-rotate 90
# 调试完毕后 sudo systemctl start piboard 恢复服务
```

---

## 技术栈

| 组件 | 技术 |
|------|------|
| 显示渲染 | Python + pygame（SDL2 kmsdrm 后端） |
| 点阵字体 | 自定义 bitmap + pygame.draw.circle |
| Web 控制台后端 | Flask + flask-sock（WebSocket） |
| Web 控制台前端 | Vanilla JS（无框架） |
| 数据获取 | requests + icalendar |
| 状态管理 | threading.RLock 单例 + JSON 持久化 |
| 部署 | systemd service |

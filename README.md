# PiBoard：树莓派复古点阵信息屏

**Retro Dot-Matrix Information Display for Raspberry Pi**

[中文](#中文) | [English](#english)

将天气、个人日历、英国列车动态和自定义文字，显示在一块英式车站风格的复古 LED 点阵屏上。通过手机或电脑上的局域网控制台，即可切换页面、配置数据和调整显示。

Display weather, personal calendars, UK rail updates and custom text on a retro LED dot-matrix screen inspired by British railway departure boards. Switch pages, configure data sources and adjust the display from a phone or computer on your local network.

[**v0.1.4 运行包 / Runtime ZIP**](https://github.com/XDE12138/UKTrainPiboard/releases/download/v0.1.4/PiBoard-v0.1.4-runtime.zip) · [SHA-256](https://github.com/XDE12138/UKTrainPiboard/releases/download/v0.1.4/PiBoard-v0.1.4-runtime.zip.sha256) · [全部版本 / All releases](https://github.com/XDE12138/UKTrainPiboard/releases)

> **使用私人日历或 API 密钥时请使用 `main`。** 旧运行包不含下述隐私修复和 Trainiac 支持。仅在可信局域网使用，勿将端口 8080 映射至公网。
>
> **Use `main` for private calendars or API keys.** Older releases lack the privacy fixes and Trainiac support. Keep port 8080 on a trusted LAN only.

![PiBoard v0.1.4 console with sample data](piboard/review_artifacts/impeccable/console-1440.png)

![Hybrid overview, weather and calendar with synthetic data](piboard/review_artifacts/hybrid/preview.png)

## 中文

### 控制台与点阵屏改版

控制台将五个页面集中在一个列表里。点「切换」使用已保存的设置，点「编辑」展开表单，完成后点「保存并刷新」。[查看新版界面、前后对比与验收记录](docs/impeccable-review.md)。

### 中英融合

默认使用中英融合，可在控制台「显示设置 → 基础显示」切换经典英文或隐藏概览中的铁路信息。[查看合成样例、状态规则和验证方法](docs/hybrid-display.md)。

### 项目与版本

项目面向 Raspberry Pi Zero 2W，使用 Python、pygame 和 SDL2 `kmsdrm` 直接驱动屏幕，无需桌面环境或浏览器；也支持在电脑上窗口预览。真实数据需要配置对应来源，演示数据会明确标注。

当前正式版为 [**v0.1.4**](https://github.com/XDE12138/UKTrainPiboard/releases/tag/v0.1.4)。如需保留旧控制台的中英融合版，可下载 [v0.1.3 运行包](https://github.com/XDE12138/UKTrainPiboard/releases/download/v0.1.3/PiBoard-v0.1.3-runtime.zip)。

GitHub 的源码 ZIP、tar.gz 和运行包均包含与标签一致的 `VERSION`。要直接运行，请将 `-runtime.zip` 解压到新目录。下载同名 `.sha256` 文件后，可在下载目录运行 `shasum -a 256 -c PiBoard-v0.1.4-runtime.zip.sha256`。

### 能展示什么

- Overview：天气、日程、列车状态的综合摘要。
- Train：英国铁路出发板。默认演示数据标为 DEMO；个人非商业使用可选择 Trainiac，故障时自动尝试 Huxley2，替代巴士单独标注。
- Weather：无 OpenWeatherMap API Key 时走 Open-Meteo live；有 Key 时保留 OpenWeatherMap 路径。
- Calendar：有 iCal URL 时走日历 live；未配置时显示 mock 日程。
- Custom：手工编辑的自定义看板，不属于 live 数据源。

Web 控制台端口固定为 `8080`，常用检查端点为 `/api/state`、`/api/device-status` 和 `/api/version`。

### 本地运行

建议使用 Python 3.11 或 3.12。在解压后的运行包或仓库根目录打开终端，运行以下命令。

```bash
cd piboard
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 main.py --window
```

打开 `http://localhost:8080` 查看 Web 控制台。

以下检查需要完整仓库。在根目录另开终端运行。

```bash
python3 -m compileall -q piboard
python3 tests/smoke_v0_1_1.py
python3 tests/smoke_visual.py
python3 -m unittest discover -s tests -p 'test_*.py'
```

### 部署到 Pi

已有 PiBoard 服务的设备建议使用最新 `main` 分支的[自动备份与回退脚本](docs/hybrid-display.md#部署到树莓派)。先运行 `bash piboard/deployment/deploy-hybrid.command --check` 离线检查版本和运行文件。

首次安装服务时，确认设备依赖已就绪，备份已有私有配置，再从本机仓库根目录执行以下命令。

```bash
piboard/deployment/sync-to-pi.sh 'pi-user@pi-host-or-ip'
```

也可以设置 `PIBOARD_PI_HOST=<pi-user@pi-host-or-ip>` 后运行同一脚本。脚本只同步[运行清单](piboard/deployment/runtime-files.txt)中的文件，安装 `piboard.service`，并在 Pi 运行目录生成 `BUILD_INFO`。请先独立核实 SSH 主机指纹。运行时版本可通过：

```bash
curl 'http://<pi-host-or-ip>:8080/api/version'
curl 'http://<pi-host-or-ip>:8080/api/device-status'
```

Pi service 使用 direct `kmsdrm`：

```ini
ExecStart=/usr/bin/python3 /home/<pi-user>/CC-UK-TR/piboard/main.py --portrait --display-rotate 90
Environment=SDL_VIDEODRIVER=kmsdrm
Environment=SDL_AUDIODRIVER=dummy
```

### 数据真实性边界

| 页面 | 数据边界 |
|---|---|
| Overview | 混合摘要；按各来源的配置与缓存结果标注 LIVE / MOCK / WAIT / STALE / ERROR |
| Train | 默认演示。接口故障、超时与数据过期单独标明。数据更新成功不代表列车准点 |
| Weather | 默认走 Open-Meteo。选用 OpenWeatherMap 时需提供自己的 API Key |
| Calendar | 无订阅时显示演示日程。过期日程不会进入概览 |
| Custom | 手工内容，不是 live 数据 |

### 验收记录

- [v0.1.4 控制台和点阵屏](docs/impeccable-review.md) · [v0.1.3 中英融合与状态规则](docs/hybrid-display.md) · [更新日志](CHANGELOG.md)
- **`v0.1.2` 正式版验收：[docs/v0.1.2.md](docs/v0.1.2.md)**。Release 附历史验收摘要。清理历史后，标签对应的提交编号已变化，原发行程序未变。旧克隆请先另存本地修改，再重新克隆，勿合并旧历史或推送旧标签。
- `v0.1.2-rc.1` 整理及待验收项：[docs/v0.1.2-rc.1.md](docs/v0.1.2-rc.1.md)
- 点阵字体前后对比：[字体审查记录](docs/font-review-2026-11-11.md)；下载仓库后可直接打开 [交互对比页](piboard/review_artifacts/font-review-2026-11-11/index.html)。GitHub 文件页本身不执行该 HTML。
- [视觉与交互审查](docs/visual-review-2026-11-11.md) / [运行审计与遗留问题](docs/project-audit-2026-11-10.md)
- `v0.1-demo` 历史记录：[docs/v0.1-demo.md](docs/v0.1-demo.md)
- `v0.1.1` 发布验收记录：[docs/v0.1.1.md](docs/v0.1.1.md)

### 安全说明

`main` 的控制台不回传已保存的 API 密钥或 iCal 链接。编辑时留空保留原值，勾选清除后保存才会删除。控制台没有登录或传输加密，能访问的人仍能读取位置、自定义内容和修改设置。不要分享原始接口输出或设备截图。详见[使用边界](piboard/README.md#web-控制台)。

不要提交 `piboard/data/state.json`、`piboard/BUILD_INFO`、私有 iCal URL、个人日历链接、API token、真实密钥、本机路径、真实 LAN IP 或真实 Pi 主机名。需要配置时从 `piboard/data/state.example.json` 复制到本地运行态。

### 当前限制

- 截图使用离线示例数据。设备验收反映检查时的运行状态，实时来源的可用性会变化。
- Calendar 默认配置是 mock；私人订阅不会随源码同步。重复事件和跨日事件尚未完整支持。
- 铁路实时数据依赖外部服务，不保证可用。刷新失败时只短暂保留带警告的计划时刻，数据满 2 分钟撤下，不用演示车次替代。详见[配置和限制](piboard/README.md#列车时刻train)。
- 控制台没有登录保护，只适用于受信任的局域网，不应直接暴露到公网。浏览器定位需要安全访问环境；普通局域网 HTTP 可改用手动城市。
- 写入 API 已补结构、字段类型和枚举校验；多端并发设置冲突及 OpenWeatherMap 概览兼容性仍有已知缺口，详见审计记录。
- 当前版本未做长期负载测试。以往版本的短时采样见对应验收记录。
- 运行时横竖屏切换仍需要重启进程。

更多实现细节见 [piboard/README.md](piboard/README.md)。

## English

### Project And Version

PiBoard targets the Raspberry Pi Zero 2W. It renders directly to the screen using Python, pygame and SDL2's `kmsdrm` backend, without a desktop environment or browser on the Pi. A windowed preview is also available on a computer. Live data requires the corresponding sources to be configured; demo data is explicitly labelled.

[**v0.1.4**](https://github.com/XDE12138/UKTrainPiboard/releases/tag/v0.1.4) adds a responsive console, separate switch and edit controls, and clearer LED headings. [v0.1.3](https://github.com/XDE12138/UKTrainPiboard/releases/tag/v0.1.3) introduced the hybrid Chinese and English display with the previous console.

The GitHub source ZIP, tar.gz and runtime ZIP each include a `VERSION` file matching the tag. To run the app, extract the `-runtime.zip` attachment into a new directory. Download the matching checksum and run `shasum -a 256 -c PiBoard-v0.1.4-runtime.zip.sha256` in the download directory.

### What It Displays

- **Overview:** a combined summary of weather, calendar events and rail status.
- **Train:** UK departures with labelled replacement buses. Demo is the default. Personal, non-commercial installations can opt into [Trainiac](https://github.com/trainiac-hq/docs) with automatic Huxley2 fallback.
- **Weather:** uses Open-Meteo when no OpenWeatherMap API key is configured; the optional OpenWeatherMap path remains available with a key.
- **Calendar:** reads the configured iCal subscription; without a URL, it shows mock events.
- **Custom:** a manually edited board, not a live data source.

The web console listens on port **`8080`**. Diagnostic endpoints include `/api/state`, `/api/device-status` and `/api/version`.

### Run Locally

Use Python 3.11 or 3.12. Run these commands from the extracted runtime directory or repository root.

```bash
cd piboard
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 main.py --window
```

Open `http://localhost:8080` to use the web console.

The following checks require a full checkout. Run them in a second terminal at the repository root.

```bash
python3 -m compileall -q piboard
python3 tests/smoke_v0_1_1.py
python3 tests/smoke_visual.py
python3 -m unittest discover -s tests -p 'test_*.py'
```

### Deploy To Pi

Use the latest `main` checkout for deployment tools. For an existing installation, run `bash piboard/deployment/deploy-hybrid.command --check` locally, then set `PIBOARD_PI_HOST` and run the same command without `--check`. It backs up the existing app and rolls back on a failed upgrade.

For first-time service installation, prepare the dependencies on the Pi, back up any existing private configuration and run the following command from your local checkout.

```bash
piboard/deployment/sync-to-pi.sh 'pi-user@pi-host-or-ip'
```

Alternatively, set `PIBOARD_PI_HOST=pi-user@pi-host-or-ip` and run the same script without an argument. Verify the SSH host key first. The script syncs only [listed runtime files](piboard/deployment/runtime-files.txt), installs `piboard.service` and generates `BUILD_INFO`. Read the running version and device status with these endpoints, replacing the host placeholder:

```bash
curl 'http://<pi-host-or-ip>:8080/api/version'
curl 'http://<pi-host-or-ip>:8080/api/device-status'
```

The Pi service uses direct `kmsdrm` rendering:

```ini
ExecStart=/usr/bin/python3 /home/<pi-user>/CC-UK-TR/piboard/main.py --portrait --display-rotate 90
Environment=SDL_VIDEODRIVER=kmsdrm
Environment=SDL_AUDIODRIVER=dummy
```

### Live And Demo Data

| Page | Data boundary |
|---|---|
| Overview | Mixed summary. LIVE / MOCK / WAIT / STALE / ERROR reflect each configured source and its cached result |
| Train | Demo by default. Live feeds can fail or expire. A successful refresh says nothing about punctuality |
| Weather | Open-Meteo by default. OpenWeatherMap requires your own key |
| Calendar | Demo without a subscription. Expired events are excluded from the overview |
| Custom | Manual content, not live data |

### Acceptance And Review Records

- [v0.1.4 console and display review](docs/impeccable-review.md) · [v0.1.3 hybrid display](docs/hybrid-display.md) · [Changelog](CHANGELOG.md)
- **[v0.1.2 release acceptance](docs/v0.1.2.md)**. The Release includes a historical acceptance summary. History cleanup changed commit IDs, not released runtime code. Save local changes separately and clone afresh; do not merge old history or push old tags.
- [v0.1.2-rc.1 candidate and pending checks](docs/v0.1.2-rc.1.md)
- [Font review and before/after evidence](docs/font-review-2026-11-11.md). After downloading the repository, open the [interactive comparison](piboard/review_artifacts/font-review-2026-11-11/index.html) locally; GitHub's file viewer does not execute the HTML.
- [Visual and interaction review](docs/visual-review-2026-11-11.md) / [Runtime audit and known gaps](docs/project-audit-2026-11-10.md)
- [Historical v0.1-demo record](docs/v0.1-demo.md)
- [v0.1.1 release acceptance](docs/v0.1.1.md)

Review records retain their original language; the runtime audit is in Chinese.

### Security

On `main`, the console never returns saved API keys or iCal URLs. Leave a secret input blank to retain the current value, or select the clear checkbox and save to remove it. HTTP is unencrypted and there is no login: anyone with access can still read locations and custom text or change settings. Keep raw responses and device screenshots private.

Never commit `piboard/data/state.json`, `piboard/BUILD_INFO`, private iCal URLs, personal calendar links, API tokens, real keys, personal filesystem paths, actual LAN IP addresses or private Pi hostnames. Start your local configuration from `piboard/data/state.example.json`; keep the resulting runtime state private.

### Current Limitations

- Screenshots use offline sample data. Device checks reflect a point in time. Live feeds can change availability.
- Calendar defaults to mock data. Private subscriptions are not synced with source code. Recurring and multi-day events are not fully supported.
- External rail feeds have no uptime guarantee. A failed update leaves a clearly marked timetable only until the snapshot is two minutes old. Demo data never replaces live departures automatically.
- The console has no authentication and is intended only for a trusted LAN. Do not expose it directly to the public Internet. Browser geolocation requires a secure context; use manual city entry over ordinary LAN HTTP.
- Write APIs now validate object structure, field types and enum values. Concurrent settings conflicts and OpenWeatherMap overview compatibility remain known gaps; see the runtime audit.
- Long-duration performance remains unverified. Historical measurements are recorded with the corresponding releases.
- Changing between portrait and landscape still requires a process restart.

For implementation details, see the [technical guide](piboard/README.md), whose main body is in Chinese.

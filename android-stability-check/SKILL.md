# android-stability-check — Android Monkey 稳定性压测工具

> 对指定包名的已安装 App 执行分批 Monkey 随机点击/随机事件压力测试，支持白天冒烟测试、夜间按时长稳定性测试、前台守护、登录页自动恢复、本地 Markdown 报告和 AI 风格异常分析。

## 核心定位

本技能用于补充业务自动化测试之外的稳定性、兼容性和异常交互覆盖。

它关注：
- 随机点击、随机按键、随机滑动等非业务路径是否会触发崩溃。
- 登录态过期、随机进入登录页后是否能恢复继续测试。
- Monkey 随机跳到其他 App 或系统页面后，是否能自动拉回目标 App 继续测试。
- 长时间夜间压测后是否出现 Crash、ANR、Fatal Exception 等问题。
- 第二天是否能通过本地报告快速判断运行情况和异常原因。

它不做：
- 不同步代码。
- 不安装 APK，默认目标 App 已安装。
- 不做业务流程断言。
- 不替代业务自动化测试。
- 不发送企业微信通知。
- 不写远程腾讯文档。
- 不依赖 Appium 等额外自动化框架。

## 环境要求

运行前请确认：

1. 本机可执行 `py` 或 Python 3.11。
2. 已安装 Android platform-tools，并可执行 `adb`。
3. 手机或模拟器已连接，并开启 USB 调试。
4. `adb devices` 能看到状态为 `device` 的设备。
5. 目标 App 已安装在设备上。

示例检查命令：

```bash
adb devices
adb shell pm path com.tdx.AndroidNewXN
```

## 触发后的标准交互

当用户只说“执行这个技能”“跑一下稳定性压测”“来个 Monkey 夜测”等，但没有给完整参数时，**不要直接开跑，也不要只丢一个命令**。应先给出“参数说明 + 常用跑法示例 + 推荐默认值”，再追问最少必要信息。

### 第一步：先展示最小参数卡

- `--pkg`：**必填**，目标 App 包名，例如 `com.tdx.AndroidNewXN`
- 跑法建议四选一：
  - 白天冒烟：`--count 1000`
  - 夜间定时：`--duration-minutes 120`
  - 长时间专项：`--duration-minutes 360`
  - 中断续跑：`--resume .workbuddy/monkey_reports/<run_name>`
- 可选增强：
  - 需要登录恢复：`--login-config login_config.json`
  - 不想重新拉起 App：`--no-launch`
- 可选自定义：
  - `--batch-size 1000`
  - `--throttle 300`
  - `--out-dir .workbuddy/monkey_reports`

### 第二步：给出推荐追问模板

```text
我先确认 4 项，确认后就能直接给你最终命令：
1. 包名（必填），例如 com.tdx.AndroidNewXN
2. 跑法：
   A. 冒烟 1000 事件
   B. 夜测 120 分钟
   C. 长稳 360 分钟
   D. 从上次中断续跑
3. 是否需要登录恢复（login_config.json）
4. 是否沿用默认 batch-size=1000、throttle=300、out-dir=.workbuddy/monkey_reports
```

### 第三步：按已知信息最少追问

- 已给 `--pkg`，但没说跑法：只补问跑法和可选项。
- 已给跑法，但没给 `--pkg`：先补问包名。
- 已给 `--resume`：默认沿用历史状态，但仍确认包名是否一致。
- 如果用户明确说“按默认跑”，也要至少回显最终命令，让用户知道实际会怎么执行。

## 快速开始

### 1. 白天冒烟测试（推荐）

用于快速验证设备、包名、脚本和报告链路是否正常。

```bash
py scripts\monkey_runner.py --pkg com.tdx.AndroidNewXN --count 1000 --batch-size 1000 --throttle 300
```

含义：
- 运行 1000 个随机事件。
- 每 1000 个事件检查一次前台和登录页。
- 每个事件间隔 300ms。
- 适合白天手动验证。

### 2. 夜间稳定性测试（推荐）

用于接入自动化定时任务，建议按时长运行，而不是固定事件数。

```bash
py scripts\monkey_runner.py --pkg com.tdx.AndroidNewXN --duration-minutes 120 --batch-size 1000 --throttle 300
```

含义：
- 持续运行约 120 分钟。
- 每批 1000 个 Monkey 事件。
- 每个事件间隔 300ms。
- 每批结束后检查是否还在目标 App、是否进入登录页。
- 适合夜间稳定性巡检。

### 3. 启用登录页自动恢复

如果测试过程中可能随机进入登录页，可提供登录配置：

```bash
py scripts\monkey_runner.py --pkg com.tdx.AndroidNewXN --duration-minutes 120 --batch-size 1000 --throttle 300 --login-config login_config.json
```

登录恢复只使用 `adb`、`uiautomator dump`、坐标点击和文本输入，不依赖 Appium。

## 参数说明

| 参数 | 描述 | 默认值 | 示例值 | 什么时候设置 |
|------|------|--------|--------|----------------|
| `--pkg` | 目标 App 包名 | 必填 | `com.tdx.AndroidNewXN` | 每次都要填 |
| `--count` | Monkey 总事件数；未设置 `--duration-minutes` 时生效 | `50000` | `1000`、`50000` | 白天冒烟时常用 `1000` |
| `--duration-minutes` | 按时长运行，单位分钟；设置后优先于 `--count` | 不启用 | `120`、`360` | 夜间巡检或长时间专项压测 |
| `--batch-size` | 每批 Monkey 事件数；每批结束后检查前台和登录页 | `1000` | `1000`、`500` | 通常保持 `1000`；想更频繁检查可改小 |
| `--throttle` | 事件间隔，单位 ms | `300` | `300`、`500` | 默认 `300`；设备较慢时可调大 |
| `--login-config` | 登录恢复配置 JSON 路径 | 不启用 | `login_config.json` | 会掉登录页、需要自动恢复时启用 |
| `--out-dir` | 报告输出目录 | `.workbuddy/monkey_reports` | `.workbuddy/monkey_reports` | 需要自定义产物目录时修改 |
| `--resume` | 从已有运行目录继续，沿用已完成事件数和历史快照 | 不启用 | `.workbuddy/monkey_reports/<run_name>` | Monkey / ADB 中断后续跑 |
| `--launch / --no-launch` | 测试前是否启动目标 App | 启用 | `--launch`、`--no-launch` | 默认 `--launch`；已手动拉起时可 `--no-launch` |

## 推荐配置

### 白天冒烟配置

```bash
py scripts\monkey_runner.py --pkg com.tdx.AndroidNewXN --count 1000 --batch-size 1000 --throttle 300
```

适用场景：
- 确认设备连接正常。
- 确认包名正确。
- 确认脚本能跑通。
- 确认报告能生成。

### 夜间定时稳定性配置

```bash
py scripts\monkey_runner.py --pkg com.tdx.AndroidNewXN --duration-minutes 120 --batch-size 1000 --throttle 300
```

适用场景：
- 每天凌晨自动运行。
- 连续随机操作 2 小时。
- 第二天查看报告判断是否有 Crash、ANR、Fatal Exception。

### 长时间专项压测配置

```bash
py scripts\monkey_runner.py --pkg com.tdx.AndroidNewXN --duration-minutes 360 --batch-size 1000 --throttle 300
```

适用场景：
- 周末或专项稳定性验证。
- 连续运行 6 小时。

## 登录配置

登录配置用于“恢复测试环境”，不是业务自动化测试。

当脚本检测到当前页面包含登录关键词时，会执行配置中的登录步骤；如果登录失败，则停止后续测试并在报告中标记。

### login_config.json 示例

```json
{
  "username": "test_account",
  "password": "test_password",
  "login_keywords": ["登录", "账号", "密码", "手机号"],
  "success_keywords": ["首页", "自选", "行情", "交易"],
  "post_login_wait": 3,
  "steps": [
    {"action": "tap", "x": 320, "y": 520},
    {"action": "input", "text": "${username}"},
    {"action": "tap", "x": 320, "y": 620},
    {"action": "input", "text": "${password}"},
    {"action": "tap", "x": 540, "y": 760},
    {"action": "wait", "seconds": 5}
  ]
}
```

### 支持的登录动作

| action | 说明 |
|---|---|
| `wait` | 等待指定秒数 |
| `tap` | 点击屏幕坐标 |
| `input` | 输入文本，支持 `${username}` 和 `${password}` 占位符 |
| `keyevent` | 发送 Android keyevent，例如返回键、Home 键 |

注意：
- 建议只使用测试账号。
- 坐标需要按测试设备分辨率配置。
- 如果登录页 UI 变化，需要同步调整 `login_config.json`。

## Windows 任务计划程序接入示例

如果要每天凌晨 2 点执行夜间稳定性测试，可以在 Windows 任务计划程序中配置：

### 程序

```text
py
```

### 参数

```text
scripts\monkey_runner.py --pkg com.tdx.AndroidNewXN --duration-minutes 120 --batch-size 1000 --throttle 300
```

### 起始于

```text
G:\Working\AI_Work\skills\android-stability-check
```

如果需要登录恢复，参数改为：

```text
scripts\monkey_runner.py --pkg com.tdx.AndroidNewXN --duration-minutes 120 --batch-size 1000 --throttle 300 --login-config login_config.json
```

## 执行逻辑

1. 检查 `adb` 是否可用。
2. 检查是否有设备连接。
3. 检查目标包名是否已安装。
4. 唤醒设备，并按需启动目标 App。
5. 如果配置了 `--login-config`，检查当前界面是否为登录页，必要时执行登录恢复。
6. 分批执行 Monkey：
   - 未设置 `--duration-minutes` 时按 `--count` 跑。
   - 设置 `--duration-minutes` 后按目标时长持续执行。
   - 每批按“剩余事件数”计算实际目标；如果本批未完整跑完，会优先解析 Monkey 输出中的 `Events injected` 作为实际完成事件数。
7. 如果某一批 Monkey 非 0 退出：
   - 先检查 `adb` / 设备状态。
   - 抓取失败快照（设备状态、前台页面、`dumpsys`、Monkey 输出尾部）。
   - 若设备仍在线，则重启目标 App，并对当前批剩余事件自动重试 1 次。
   - 若重试后仍失败，则判定为工具链失败，而不是直接判定 App 崩溃。
8. 每批结束后通过 `dumpsys activity activities` 检查目标 App 是否仍在前台。
9. 如果偏离目标 App，则自动启动目标 App 拉回。
10. 每批结束后通过 `uiautomator dump` 检查是否出现登录页。
11. 如果检测到登录页，则执行登录恢复；恢复失败则停止后续批次并写入报告。
12. 保存原始日志 `monkey.log`。
13. 扫描 Crash、ANR、Fatal Exception、SecurityException、Native crash、IOException 等异常。
14. 生成单次报告 `report.md`，并更新历史索引 `index.md`。

## 输出目录

```text
.workbuddy/
└── monkey_reports/
    ├── 2026-05-19_020000_com.tdx.AndroidNewXN/
    │   ├── monkey.log
    │   └── report.md
    └── index.md
```

## 查看报告

### 查看历史索引

```text
.workbuddy\monkey_reports\index.md
```

`index.md` 会记录每次测试的：
- 时间
- 包名
- 请求事件数
- 完成事件数
- 结果
- Crash 次数
- ANR 次数
- 登录恢复次数
- 前台拉回次数
- 单次报告链接

### 查看单次报告

```text
.workbuddy\monkey_reports\2026-05-19_020000_com.tdx.AndroidNewXN\report.md
```

报告包含：
- 总体状态。
- 运行模式（按事件数 / 按时长）。
- 目标测试时长。
- 完成事件数（优先按实际注入事件数统计）。
- 设备信息。
- Crash / ANR / Fatal Exception / IOException 统计。
- 前台拉回次数。
- 登录恢复次数。
- 批次重试次数。
- 失败快照路径列表。
- 异常摘要。
- AI 风格异常分析。
- 修改建议。
- 原始日志路径。

## AI 异常分析规则

脚本会基于日志做规则型分析：

| 情况 | 判断 |
|---|---|
| Crash / Fatal Exception | 应用级稳定性异常，结果失败 |
| ANR | 应用级稳定性异常，结果失败 |
| Native crash | 应用级稳定性异常，结果失败 |
| SecurityException | 需要关注权限或组件调用问题 |
| `/dev/input/event* EACCES` | 通常是非 root 设备 Monkey 权限噪声，不代表 App 崩溃 |
| Monkey 批次非 0 退出且设备仍在线 | 先按工具链中断处理，自动重启 App 并对当前批剩余事件重试 1 次 |
| Monkey 重试后仍失败 | 结果标记为工具链失败（如 `STOPPED_MONKEY_KILLED_AFTER_RETRY`），表示压测执行器中断，不等于 App Crash |
| 前台拉回次数较多 | 可能频繁跳出目标 App，需要关注外部跳转、系统弹窗或 WebView |
| 登录恢复失败 | 说明登录配置可能失效，需要调整坐标、关键词或等待时间 |

## 注意事项

- `--throttle 300` 是默认推荐值，更接近真实用户随机操作。
- 不建议默认使用过低 throttle，例如 `50ms` 或 `80ms`，除非明确做压力破坏测试。
- 夜间定时任务建议使用 `--duration-minutes`，不要只依赖固定事件数。
- `.workbuddy/` 是运行产物目录，已加入 `.gitignore`，不建议提交到仓库。
- 如果测试设备分辨率、登录页布局或输入法变化，登录配置坐标可能需要调整。
- 如果报告中只有 `/dev/input/event* EACCES`，且 Crash/ANR/Fatal 为 0，通常无需修改 App。
- “自动恢复”指的是重新拉起目标 App，并启动新的 Monkey 批次继续任务，不是复活已经被系统杀掉的旧 Monkey 进程。

---
## 断点续跑与分级自愈（2026-06-11 新增）

### 续跑示例

```bash
py scripts\monkey_runner.py --pkg com.tdx.AndroidNewXN --resume .workbuddy/monkey_reports/<run_name>
```

适用场景：
- Monkey 进程被系统杀掉，但你想从已完成进度继续，而不是整轮重跑。
- 设备短暂离线、ADB 抖动后，上一轮已经写出了 `state.json`。

### 当前恢复链

当某批 Monkey 异常退出时，脚本会优先：
1. 保存当前进度到 `state.json`
2. 抓取失败快照
3. 尝试 `adb reconnect`
4. 必要时执行 `adb reboot` 并等待设备恢复
5. 重新拉起目标 App、拉回前台、必要时恢复登录
6. 对当前批剩余事件继续执行

说明：
- 这是一种“同一脚本内的轻量自愈 + 目录级断点续跑”。
- 当前还不是独立 supervisor 进程；如果 Python 进程本身退出，可用 `--resume` 从最近进度继续。

*更新于 2026-06-11 · Agent Created: true*

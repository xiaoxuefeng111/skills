# android-stability-check — Android Monkey 稳定性压测工具

> 对指定已安装 App 执行分批 Monkey 随机事件压测，支持白天 smoke、夜间按时长巡检、前台守护、登录页自动恢复、本地 Markdown 报告，以及 Workbuddy 定时任务复用。

## 核心定位
本技能用于补充业务自动化测试之外的稳定性、兼容性和异常交互覆盖。

它关注：
- 随机点击、按键、滑动等非业务路径是否触发 Crash / ANR / Fatal Exception
- 随机进入登录页后能否自动恢复并继续测试
- 跳出目标 App 后能否自动拉回
- 长时间巡检后能否通过本地报告快速判断整体情况

它不做：
- 安装 APK
- 业务流程断言
- 企业微信/IM 通知
- 远程文档写入
- 依赖 Appium 的 UI 自动化编排

## 环境要求
运行前确认：
1. 本机可执行 `py` / Python 3.11
2. 已安装 Android platform-tools，并可执行 `adb`
3. 手机或模拟器已连接，并开启 USB 调试
4. `adb devices` 能看到状态为 `device` 的设备
5. 目标 App 已安装在目标设备上

示例检查：

```bash
adb devices
adb shell pm path com.example.app
```

## 三种入口（必须区分）

### 入口 A：普通手动执行
当用户说：
- 执行这个技能
- 跑一下稳定性压测
- 来个 Monkey 夜测
- 对某个 App 做 smoke / nightly / longrun

且**没有明确提 Workbuddy 配置**、也**没有给 `profile=...`** 时：
- 走普通手动执行逻辑
- 不强制引入 profile
- 不强制先做入库

### 入口 B：配置 Workbuddy 定时任务
只有当用户明确说类似：
- 配置 Workbuddy 定时任务
- 保存一个夜测配置
- 生成自动化任务配置
- 给某个设备 + 某个应用生成 profile

才进入 Workbuddy 配置流。

### 入口 C：按 profile 直接执行
如果输入中已包含：

```text
profile=<device_serial>__<pkg>__<run_kind>
```

则直接按 profile 执行：
- 不再追问设备
- 不再追问包名
- 不再追问跑法
- 直接加载 `.workbuddy/monkey_profiles/<key>.json`
- 使用其中保存的设备、包名、跑法和参数执行

如果 profile 不存在或内容不完整：
- 直接报错
- 提示用户先手动配置一次该 profile
- 不允许静默回退 default
- 不允许现场猜测其他设备或其他 App

## 首次使用规则（新增，必须遵守）

### 原则
**首次使用且尚未提供可直接执行的 profile 时，实施前必须先提示用户补充输入，不得直接开跑。**

### 什么算“可直接执行”
以下任一情况成立，才允许直接实施：
1. 用户已提供 `profile=...`
2. 用户已明确给全以下关键信息：
   - `pkg`
   - `run_kind`（`smoke` / `nightly` / `longrun` / `resume`）
   - `device`（多设备必须选定；单设备也应回显确认）
   - 如涉及登录恢复，则给出 `login-config`

### 首次使用时的实施前提示
如果是第一次帮用户跑这个应用，或用户只说“跑一下”“测一下”“执行一下”，但信息不全：
- 先说明“需要先补齐执行信息”
- 再提示用户输入必要字段
- 信息补齐后再实施
- **默认不强推入库，不默认创建 profile**

### 首次使用最小追问模板
建议按以下顺序提示：
1. 目标包名 `pkg`
2. 跑法 `run_kind`：
   - `smoke`：快速冒烟，先小规模跑一轮，确认 App 基本稳定（推荐首次使用）
   - `nightly`：常规夜间巡检，适合日常定时任务
   - `longrun`：长时间压测，适合专项稳定性验证
   - `resume`：从上一次中断的运行目录继续，不是首次运行选项
3. 设备选择：
   - 0 台：直接报错
   - 1 台：自动识别并回显确认
   - 多台：列出并让用户选
4. 是否需要 `login-config`

补充规则：
- 首次使用默认优先引导 `smoke`
- 只有用户明确说“继续上次中断任务”时，才引导 `resume`
- 如果用户选择 `resume`，应同时要求提供 `--resume` 对应运行目录

### 首次使用示例
用户：
```text
帮我跑一下这个技能
```

正确回应应类似：
```text
首次执行前需要先补齐参数。请告诉我：
1. 目标包名（pkg）
2. 跑法（run_kind）：
   - `smoke`：快速冒烟，推荐首次使用
   - `nightly`：常规夜测
   - `longrun`：长时压测
   - `resume`：从历史运行继续（如果选这个，请同时提供 `--resume` 对应目录）
3. 是否使用当前在线设备（若有多台我会列出来让你选）
4. 是否需要登录恢复配置（login-config）
```

## 标准回复模板

### 模板 A：首次使用时的标准回复模板
```text
首次执行前需要先补齐参数，我再开始实施。

请告诉我这几项：
1. 目标包名（pkg），例如：`com.example.app`
2. 跑法（run_kind）：
   - `smoke`：快速冒烟，先小规模跑一轮，确认 App 基本稳定（推荐首次使用）
   - `nightly`：常规夜间巡检，适合日常定时任务
   - `longrun`：长时间压测，适合专项稳定性验证
   - `resume`：从上一次中断的运行目录继续，不是首次运行选项
3. 目标设备：
   - 如果当前只有 1 台在线设备，我会回显给你确认
   - 如果有多台设备，我会列出来让你选
4. 是否需要登录恢复配置（login-config）：
   - 不需要就回复：`无`
   - 需要就提供对应 JSON 路径

补齐后我再开始执行。
如果你已经有现成配置，也可以直接发：
`profile=<device_serial>__<pkg>__<run_kind>`
```

### 模板 B：Workbuddy 配置开始时的标准回复模板
```text
我现在开始为你配置 Workbuddy 定时任务。

先确认这几项：
1. 目标设备
{device_list}

2. 目标包名（pkg）
例如：`com.example.app`

3. 跑法（run_kind）
- `smoke`：快速冒烟，适合首次接入或先验证流程
- `nightly`：常规夜测，适合日常定时任务
- `longrun`：长时压测，适合专项稳定性验证

4. 是否需要登录恢复配置（login-config）
- 不需要：回复 `无`
- 需要：提供 JSON 路径

你回复后，我会：
- 生成 profile key：`<device_serial>__<pkg>__<run_kind>`
- 保存到 `.workbuddy/monkey_profiles/`
- 返回可直接复制到 Workbuddy 的 `profile=...`
```

### 模板 C：Workbuddy 配置完成后的标准回复模板
```text
Workbuddy 配置已生成完成。

建议任务名称：
`夜测-<pkg>-<device_label>`

可直接复制的 Workbuddy 提示词：
`profile=<device_serial>__<pkg>__<run_kind>`

Profile 文件位置：
`.workbuddy/monkey_profiles/<device_serial>__<pkg>__<run_kind>.json`

后续如果你要直接执行，也可以使用：
`py scripts\monkey_runner.py --profile <device_serial>__<pkg>__<run_kind>`
```

## Workbuddy 配置流
仅在“明确要配置 Workbuddy 定时任务”时触发。

规则：
1. 先检查 `adb` 是否可用
2. 获取在线设备列表
3. 设备 0 台：直接报错
4. 设备 1 台：自动选中并回显
5. 设备多于 1 台：按序号列出供用户选择
6. 再询问包名
7. 再询问跑法（`smoke` / `nightly` / `longrun`）
8. 自动生成 profile key：

```text
<device_serial>__<pkg>__<run_kind>
```

9. 保存到：

```text
.workbuddy/monkey_profiles/
```

10. 最后必须返回给用户两段可复制内容：

**建议任务名称：**
```text
夜测-<pkg>-<device_label>
```

**Workbuddy 提示词：**
```text
profile=<device_serial>__<pkg>__<run_kind>
```

## Workbuddy 配置时的设备展示格式
建议按下面格式展示：

```text
检测到 2 台可用设备：
1. Pixel 8 Pro | serial=ABC123456 | state=device
2. vivo X100   | serial=XYZ789000 | state=device
```

注意：
- 用户通常不知道 device serial，必须由技能负责列出
- 真正绑定的是 `device_serial`
- `device_label` 只用于展示

## CLI 参数要点
脚本入口：

```bash
py scripts\monkey_runner.py
```

关键参数：
- `--pkg`：目标 App 包名
- `--device`：目标设备 serial
- `--profile`：profile key 或 JSON 路径
- `--count`：事件数模式
- `--duration-minutes`：时长模式
- `--batch-size`：每批事件数
- `--throttle`：事件间隔 ms
- `--login-config`：登录恢复配置
- `--out-dir`：报告输出目录
- `--resume`：从历史运行目录继续
- `--launch / --no-launch`：是否先启动 App

参数优先级：

```text
显式 CLI 参数 > profile 配置 > 脚本默认值
```

## 推荐跑法

### 白天 smoke
```bash
py scripts\monkey_runner.py --pkg com.example.app --count 1000 --batch-size 1000 --throttle 300
```

### 夜间稳定性巡检
```bash
py scripts\monkey_runner.py --pkg com.example.app --duration-minutes 120 --batch-size 1000 --throttle 300
```

### 长时专项压测
```bash
py scripts\monkey_runner.py --pkg com.example.app --duration-minutes 360 --batch-size 1000 --throttle 300
```

### 断点续跑
```bash
py scripts\monkey_runner.py --pkg com.example.app --resume .workbuddy/monkey_reports/<run_name>
```

### 按 profile 执行
```bash
py scripts\monkey_runner.py --profile ABC123456__com.example.app__nightly
```

### 按 profile 临时覆盖参数执行
```bash
py scripts\monkey_runner.py --profile ABC123456__com.example.app__nightly --throttle 500
```

## `--resume` 规则
- `--resume` 保持原有语义：从已有运行目录继续
- 如果和 `--profile` 同时使用，必须校验设备 / 包名 / 跑法是否一致
- 不一致时直接失败，避免跑错目标

## 登录恢复配置
`login_config.json` 仅用于“恢复测试环境”，不是业务自动化测试。

示例：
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

支持动作：
- `wait`
- `tap`
- `input`
- `keyevent`

## 输出目录
运行产物写入：

```text
.workbuddy/
└── monkey_reports/
```

Workbuddy profile 写入：

```text
.workbuddy/
└── monkey_profiles/
```

`.workbuddy/` 为本地运行产物目录，不建议提交到仓库。

## 错误处理原则
必须遵守：
- 不猜
- 不乱切
- 不静默兜底

具体要求：
- profile 找不到：直接失败
- profile 缺字段：直接失败
- 指定设备不在线：直接失败
- 指定包未安装：直接失败
- 不允许自动切到其他在线设备
- 不允许因为只剩 1 台别的设备在线就偷跑到别的设备

## 执行时的总体逻辑
1. 检查 `adb`
2. 确认目标设备
3. 确认目标包已安装
4. 唤醒设备并按需启动 App
5. 如配置了 `--login-config`，先检查是否在登录页并尝试恢复
6. 分批执行 Monkey
7. 每批后检查前台是否仍为目标 App
8. 如偏离则自动拉回
9. 检查是否进入登录页，必要时自动恢复
10. 保存 `monkey.log`
11. 扫描 Crash / ANR / Fatal Exception / SecurityException / Native crash / IOException
12. 生成 `report.md`
13. 更新历史索引 `index.md`

## 使用本技能时的回答要求
- 如果是普通手动执行：保持最小追问逻辑
- 如果是首次使用且参数不全：实施前先提示用户补输入
- 如果是 Workbuddy 配置：必须输出可复制的 `profile=...`
- 如果是 `profile=...` 直接执行：不要再追问设备 / 包名 / 跑法
- 如果发生 profile / 设备 / 包错误：直接明确报错，不做猜测

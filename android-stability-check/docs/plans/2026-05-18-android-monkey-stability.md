# Android Monkey Stability Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 将 android-stability-check 改造成夜间分批 Monkey 随机压力测试工具，支持运行中登录页检测、自动登录恢复和本地 Markdown 报告。

**Architecture:** `scripts/monkey_runner.py` 负责 CLI、ADB 调用、分批 Monkey 执行、登录恢复、日志分析和报告生成。`SKILL.md` 与 `skill-config.json` 只描述当前能力边界，不再包含代码同步、通知或远程文档同步。

**Tech Stack:** Python 标准库、adb、uiautomator dump、Markdown 报告。

---

### Task 1: 文档与配置

**Files:**
- Modify: `SKILL.md`
- Modify: `skill-config.json`

**Steps:**
1. 删除 git 同步、腾讯文档、企微通知说明。
2. 描述夜间分批 Monkey、登录恢复、本地报告。
3. 更新触发词、参数和边界说明。

### Task 2: 脚本测试

**Files:**
- Create: `tests/test_monkey_runner.py`

**Steps:**
1. 测试登录配置变量替换。
2. 测试异常关键词分析。
3. 测试 Markdown 报告生成包含核心字段。

### Task 3: 脚本实现

**Files:**
- Modify: `scripts/monkey_runner.py`

**Steps:**
1. 增加 CLI 参数：`--batch-size`、`--login-config`、`--out-dir`、`--launch`。
2. 增加登录配置加载与步骤执行。
3. 增加 UI dump 登录页检测。
4. 增加分批 Monkey 执行。
5. 增加日志分析、`report.md` 和 `index.md` 生成。

### Task 4: 验证

**Commands:**
- `python -m pytest tests/test_monkey_runner.py -v`
- `python -m py_compile scripts/monkey_runner.py`
- `python scripts/monkey_runner.py --help`

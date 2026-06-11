# Monkey Resume & Recovery Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 为 Monkey 稳定性脚本增加断点续跑与分级自愈恢复能力，提升长时间跑完率与自动恢复能力。

**Architecture:** 在 `scripts/monkey_runner.py` 的主循环内新增状态文件持久化与恢复链函数，避免引入新进程。测试仍集中在 `tests/test_monkey_runner.py`，优先覆盖纯逻辑与可注入恢复流程。

**Tech Stack:** Python 标准库、adb、现有 Markdown 报告。

---

### Task 1: 断点续跑状态模型

**Files:**
- Modify: `scripts/monkey_runner.py`
- Test: `tests/test_monkey_runner.py`

**Steps:**
1. 写失败测试：状态保存/读取与剩余事件计算。
2. 运行单测，确认按“函数不存在/字段不匹配”失败。
3. 实现最小状态读写函数与 resume 解析。
4. 运行单测，确认通过。

### Task 2: 分级自愈恢复链

**Files:**
- Modify: `scripts/monkey_runner.py`
- Test: `tests/test_monkey_runner.py`

**Steps:**
1. 写失败测试：先 adb reconnect 成功则不 reboot；reconnect 失败再 reboot。
2. 运行单测，确认失败。
3. 实现最小恢复链函数。
4. 运行单测，确认通过。

### Task 3: 主循环接入 resume 与恢复链

**Files:**
- Modify: `scripts/monkey_runner.py`
- Test: `tests/test_monkey_runner.py`

**Steps:**
1. 写失败测试：resume 后从剩余事件继续；恢复成功后结果保持 PASS。
2. 运行单测，确认失败。
3. 以最小改动接入主循环与 summary/report 字段。
4. 运行单测，确认通过。

### Task 4: 文档与验证

**Files:**
- Modify: `SKILL.md`

**Steps:**
1. 补充 `--resume` 与恢复行为说明。
2. 运行 `py -m py_compile scripts\monkey_runner.py`。
3. 运行 `py scripts\monkey_runner.py --help`。
4. 运行 `py -m unittest tests.test_monkey_runner -v`。

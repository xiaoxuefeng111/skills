# Monkey Resume & Recovery Design

**Date:** 2026-06-11

## Goal
在现有 `scripts/monkey_runner.py` 基础上增强两类能力：
1. 长时间运行时可从最近进度继续，而不是整轮作废。
2. 设备/ADB/Monkey 波动时尽量自动自愈后继续跑。

## Scope
本轮只做最小可落地增强，不新增独立 supervisor 进程，不改报告主结构。

## Chosen Approach
### 1. 断点续跑
- 在运行目录中写入 `state.json`
- 记录字段：`package`、`run_mode`、`requested_events`、`completed_events`、`batch_index`、`last_result`、`updated_at`
- 每批成功结束后刷新状态
- 新增 `--resume <run_dir>`，从已有运行目录继续；日志追加写入

### 2. 分级自愈恢复链
针对 `STOPPED_MONKEY_KILLED` / `STOPPED_DEVICE_OFFLINE` 等中断，按以下顺序恢复：
1. `wake_device`
2. `launch_package`
3. `ensure_target_foreground`
4. `recover_login_if_needed`
5. `adb reconnect`
6. 必要时 `adb reboot` + 等待设备回到 `device`

只要某一级恢复成功，就继续后续批次；全部失败才终止。

### 3. 报告增强
- 在 summary 中新增恢复相关计数：`adb_reconnect_count`、`device_reboot_count`、`resume_used`
- 报告中补充状态文件路径和是否从断点恢复

## Why This Approach
- 直接命中用户要的 A+B：长时间跑完率 + 自动恢复能力
- 仅在主循环与报告层增量修改，避免引入多进程复杂度
- 便于后续再演进出真正的外层 supervisor

## Non-Goals
- 不做独立守护进程
- 不做跨多设备调度
- 不做远程通知/上传

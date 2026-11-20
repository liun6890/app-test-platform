# 任务恢复缺口收口设计

## 背景

昨晚的批次有 7 台设备，其中 6 台已产生完整报告，1 台在 ADB 断连后停在 `needs_manual_resume`。任务汇总已经是 `completed_with_gaps`，但 `job.json` 仍保持活动状态，导致控制台继续显示活动任务和已释放设备卡片。

## 目标

当恢复调度发现任务已经超过计划运行窗口、没有仍在运行的本地进程或持久化设备 claim，并且至少存在设备报告或 checkpoint 时，将包含 `needs_manual_resume` 的批次收口为 `completed_with_gaps`。收口必须保留现有报告、写入结束时间和非零退出码，并让设备重新可被后续任务选择。

在计划窗口内，`needs_manual_resume` 仍然是可人工 Resume/End 的活动状态；显式 Resume 请求继续绕过自动恢复开关和等待期限。离线设备不会在收口过程中收到 ADB 或 Fastbot 指令。

活动任务页面只展示仍需要操作的设备。已完成设备保留在报告汇总和任务设备总数中，但不再以可操作的活动卡片占据恢复区域；进度平均值仍按任务全部设备计算。

## 方案

后端在 `_dispatch_persisted_recovery_once` 中把没有显式 Resume 请求的 `needs_manual_resume` 设备记为人工缺口，而不是静默跳过。扫描完成后，已有的运行窗口判断负责在超时后写入 `completed_with_gaps`；在窗口内继续保持 `needs_manual_resume`。只有存在持久化报告或 checkpoint 时才允许这条收口路径，避免尚未启动的任务因时间戳异常被误标为完成。

前端新增活动设备筛选 helper。`taskDevicesForRun` 继续返回全部设备供报告和总体进度使用；活动监视器改用筛选后的设备列表，只保留非终态设备或仍有恢复/结束动作的设备。终态设备仍通过报告页可见。

## 验收标准

1. 手动恢复模式、任务窗口已过、一个设备为 `needs_manual_resume` 且已有 checkpoint 时，刷新任务后状态为 `completed_with_gaps`，`finishedAt` 非空，`exitCode` 为 1。
2. 同一状态在任务窗口内刷新后仍为 `needs_manual_resume`，不会调用 `_launch_job_cli`。
3. 仍有 live process 或 durable claim 时不会提前收口。
4. 前端活动设备 helper 排除 `passed`、`completed`、`stopped` 等终态设备，`runProgress` 仍按全部设备计算。
5. 现有 Python 和前端测试全部通过。

## 非目标

- 不修改昨晚批次已有的报告内容，不自动恢复离线手机。
- 不在本次变更中处理 ADB 版本固定、服务 PID 文件、retention 规则或 Fastbot 日志解析器提交。

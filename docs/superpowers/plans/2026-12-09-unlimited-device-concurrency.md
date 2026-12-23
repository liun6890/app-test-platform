# 取消固定设备并发上限实施计划

**目标：** 用户决定并发数量，系统不再限制为固定台数。

**实现：** 在当前工作区做局部修改，保留已有修改；前端、草稿、模板、API、CLI 配置和调度统一去掉固定截断，仅保留正整数和实际设备数边界。使用现有 Python unittest/pytest、Node/Vite 测试和 TypeScript 构建。

- [x] 修改配置用例：加载 10、40、100 个 worker 后值保持；非法值拒绝。
- [x] 补充后端用例：80 台设备草稿保存恢复无丢失；默认/模板数量保持；通用和模板 API 的 40/100 请求正确取实际设备数上限。
- [x] 补充调度用例：模拟 12 台设备，验证首批同时启动 12 个进程，手动设置较低并发时仍按设置分批。
- [x] 补充前端用例：有效正整数超过 9/32 仍有效，0、负数、小数、非有限数拒绝。
- [x] 先运行上述测试，确认旧代码在固定上限处失败。
- [x] 移除 `core/configuration.py`、`main.py`、`frontend/server.py`、`frontend/console_utils.py`、`frontend/src/lib/runs.ts`、`App.tsx`、`pages/pages.tsx` 的固定限制。
- [x] 运行相关 Python 测试与前端测试/构建；检查差异不覆盖已有修改。
- [x] 确认无活动任务，重启当前后端并验证健康、默认配置与草稿读取；草稿提交通过隔离测试验证，不启动压测。

运行：`python -m pytest tests/test_configuration.py tests/test_main_helpers.py frontend/tests/test_server.py`；在 frontend 下运行 `npm.cmd test`、`npm.cmd run build`。若相关完整测试耗时较长，先运行新增用例，再完成对应文件回归。

验证结果：配置/API/调度 162 项、主流程 105 项 Python 测试通过；前端串行测试 18 项通过，TypeScript/Vite 构建通过。系统 Python 已恢复后端（启动器默认虚拟环境无法写入 E 盘运行目录）；前后端健康、配置/草稿接口和当前 Vite 页面模块均已验证，并发输入框已没有 max 属性。

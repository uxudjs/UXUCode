# 动态磁盘预算执行账本

当前候选版本：`5.9.0`。D1/M1 属于已完成的 5.2.0。

批准：用户2026-11-14明确授权完整实施与验证；已批准计划快照work-products/debug/gpu-backfill-disk-demand/approved-plan.md。
任务状态与勾选为同次原子写入的派生镜像。

|任务|状态|标记|attempt|owner|
|---|---|---|---|---|
|D1|completed|[x]|D1-01|/root|
|M1|completed|[x]|M1-01|/root|

基线：work-products/debug/gpu-backfill-disk-demand/baseline/paths.json；no_replace=true。历史plan/todo原字节已保存在该基线。
RED：新MCP磁盘合同测试3项中2项失败：无声明仍放行、新合同不接受。

追加授权仅覆盖独立临时目录中的合成 CPU 测试。测试使用目录内的 .venv 及通过完整性清单校验的隔离 Node。

终态收据：D1-01，owner=/root，完成于2026-11-14；版本5.2.0。Linux CPU72/72、Linux MCP与启动链26/26、统一14项门禁通过，双宿主runtime同字节。服务器临时目录已删除并经独立连接核验；结果和证据位于work-products/debug/gpu-backfill-disk-demand/result.md。

必要门禁修复：补回原仓库缺失的精确历史对象，保留原HEAD及冻结证据；归一文档/测试夹具的Windows换行。额外写集仅OpenClaw的validate-profile测试夹具一行，原字节已单独保留于当前debug目录。原有未跟踪sampling文件未修改；未提交、推送、安装缓存或升级现有实验。

M1 完成。本机原生安装和独立宿主探针通过，验证了 5.2.0 的七项工具、磁盘必填合同和配置完整性。隔离验证通过 13 项 Linux CPU 测试及原生 MCP 状态链，以原断点和累计运行时间验证交接，确认续跑后写出新断点。下游执行记录与任务数据留在对应项目的本地证据中。

## E1 任务成本与调试效率

|任务|状态|标记|attempt|owner|
|---|---|---|---|---|
|E1|completed|[x]|cost-01|main-agent|

按用户 2026-11-21 的完整交付指令执行。计划快照与新增写集的原始字节收据位于 work-products/debug/task-cost-5.3.0/。

仓库验收通过。5.2.0 对照与 5.3.0 均通过 14 项门禁。新版工作流 181/181、OpenClaw 34/34、GPUBackfill 20 项通过，11 项 Linux 专用测试在 Windows 上按原合同跳过。双宿主 standard 同编码器回放中，评审 Hook 为 253 → 212 token，含技能正文的 debug 为 495 → 484，普通 stats 为 344 → 340。记录量为插件输入，供应商账单未计量。

交付提交 `73d72e0` 已推送 GitHub main，从远端重新克隆后再次通过 14 项门禁。Codex 原生市场安装 5.3.0，80 个文件与发布源码逐一匹配，新进程载入 20 个技能和 7 个 GPUBackfill 工具。安装后宿主将三个既有 Hook 标为 modified，实际回环请求验证它们在等待用户信任时被跳过。三语指南已补充原生复核入口。

E1 终态收据（cost-01）。独立新 Codex 进程确认 SessionStart、UserPromptSubmit、SubagentStart 均 enabled/trusted，来源为 5.3.0。原生评审请求在宿主完成信任复核后向本机回环端点送达了新版启动和评审两条策略，进程正常完成。安装包 80 个文件逐字节复核通过。该回环验收的外部模型调用为零。验收明细位于 work-products/ship/5.3.0/验收.md。

## 5.8.0 候选验收

U1、P1、R1 已通过发布门禁。Windows 通过 14 项检查。隔离 Linux 通过 111 项 Python 测试和 39 项 Node 测试，包括发行中断后的重试。混合发行使用 5.7.0 原始运行时，验证原 worker 继续执行、新版接续和计划内作业实际并行。独立 Codex 由 5.7.0 升至 5.8.0 并发现 9 个 MCP 工具。三语 README 示例通过提交与规划工具的参数校验。

## 5.9.0 候选验收

R2 已完成仓库验收。Windows 通过 14 项检查，隔离 Linux 通过 114 项 Python 测试和 40 项 Node 测试。合成主机可用 6144 MiB 时，规划、提交和启动前复核采用验证后的 4096 MiB 估算，原硬上限及原生租约仍记录 8192 MiB。覆盖无量测、零重试、末次尝试、跨 worker 续跑和停存期间硬超限。真实 5.8.0 运行时参与混合发行验证。独立 Codex 加载 5.9.0 和 9 个工具，核对规划与提交使用相同的 RAM 估算字段。

# UXUCode 使用指南

[返回 README](../README.md)

## 1. 产品定位与适用场景

UXUCode 为 Claude Code 和 Codex 提供同一套软件工程工作流，帮助你把需求澄清、计划、实现、调试、测试、评审、简化和发布门禁连成可验证的过程。两个宿主使用不同的命令前缀，但任务含义和结果一致。

适合使用 UXUCode 的场景包括：

- 新功能、跨模块修改或验收标准尚未明确；
- 已有明确要求，需要拆分计划并逐项实施；
- 已观察到错误，需要先复现再修复；
- 合并或发布前，需要检查质量、安全、兼容性和回滚条件；
- 已验证功能正确，希望安全地降低复杂度。

如果你也使用 OpenClaw，可以把 UXUCode 的执行与输出策略应用到指定 workspace。它与 Claude Code、Codex 插件分别安装。

## 2. 快速开始

1. 按第 3 节选择并安装宿主。
2. 按第 4 节运行最短验证命令。
3. 在 Claude Code 或 Codex 直接描述任务和限制。需要指定流程时再用第 5 节的命令。

会话启动时，UXUCode 提示模型直接处理简单请求，其余按意图选择当前需要的技能。普通消息不会触发额外的分类请求或追加路由提示。选择流程不会授予操作权限。

- 「只审查这次改动」只报告问题，保留文件原样。
- 「修复这个错误并补测试」先复现问题，再做最小修复并验证。
- 「用最少的实验检验这个假设，先别跑」先给出基线、控制变量和否证条件，等待执行授权。

Claude Code 使用 `/uxu-code:<command>`，Codex 使用 `@<command>`。例如：

```text
/uxu-code:plan
@plan
```

除 `mode` 和 `clean` 外，一般公开命令把命令入口和可选内联参数写在首行；后续行属于同一命令的任务正文。路由会保留任务正文内部换行，只去除无意义的首尾空白。

Claude Code 示例：

```text
/uxu-code:audit inspect gates
重点检查状态生命周期，
不要修改文件。
```

Codex 示例：

```text
@audit inspect gates
重点检查状态生命周期，
不要修改文件。
```

`mode` 仍严格只接受单行，并且必须只有一个 `auto|standard|lite|full|ultra|off` 参数。`clean` 也严格只接受单行：无参数仅做零写入预览，精确的 `apply` 才会在检查后执行；两者都不得追加多行任务正文。

`ship` 只给出合并或发布就绪结论，不会自行提交、推送或部署。

## 3. 按宿主安装

先在系统终端克隆仓库并进入目录：

```bash
git clone https://github.com/uxudjs/UXUCode.git
cd UXUCode
```

### 3.1 Claude Code

在系统终端、UXUCode 仓库根目录运行：

```bash
claude
```

进入 Claude Code 会话后运行：

```text
/plugin marketplace add ./Claude
/plugin install uxu-code@uxu-code-claude
/reload-plugins
```

本地 Marketplace 会引用克隆目录，请保留该目录。

### 3.2 Codex CLI

在系统终端、UXUCode 仓库根目录运行：

```text
codex plugin marketplace add ./Codex
codex plugin add uxu-code@uxu-code-codex
```

安装后重启 Codex。本地 Marketplace 会引用克隆目录，请保留该目录。

### 3.3 OpenClaw

在系统终端、UXUCode 仓库根目录中，把引号内的占位文字替换为目标 workspace 的绝对路径，先预览再安装：

```text
node OpenClaw/scripts/install-profile.js --workspace "<请替换为OpenClaw工作区绝对路径>" --dry-run
node OpenClaw/scripts/install-profile.js --workspace "<请替换为OpenClaw工作区绝对路径>"
```

安装后启动新的 OpenClaw 会话，让 workspace 文件重新加载。

## 4. 第一次使用

**GPUBackfill（Codex / Claude Code）**

插件内置本地 stdio MCP，不新增公开命令。客户端使用已有 Node.js 20+ 和 OpenSSH；执行端为 Linux + NVIDIA，使用用户指定的现存绝对 Python 3.8+ 解释器，仅用标准库，不安装依赖。每次调用传入 `target: {host?, root, python}`：`host` 是已配置的 SSH 目标，省略时为 Linux 本机；`root` 是现存绝对项目目录，`python` 是解释器绝对路径。保留 SSH 主机密钥校验。OpenClaw 不接入此 MCP。

`gpu_probe` 会列出所有 GPU 的序号、UUID、型号、总显存、空闲显存、利用率和进程。AI 应展示清单，只有你已授权的特定队列仍在 `confirmed_queues` 中且未暂停，才可沿用。缺少授权或存在歧义时先询问。首次选卡或硬件变化时由你选择部分或全部 GPU，全选仅限当前清单中的 UUID。确认后才用 `gpu_create_queue` 提交 `gpu_uuids`、`inventory_id` 和 `selection_confirmed: true`。忙卡可选，准入时等待资源。共享 GPU 的队列须使用同一服务器协调根。

宿主加载新版 MCP 后，下次调用已有项目时验证并原子切换该项目 `.gpubackfill/` 的发行版本。已运行的 worker 继续使用原版本。`gpu_status` 或 `gpu_probe` 可自动接回原生私有协调根中已获授权的旧版本作业，前提是能证明目标从未启动，或具备匹配的 STOP、退出码 75、同次检查点与剩余预算。尚未部署的项目仍可只读探测。`gpu_prepare` 用于单独准备发行。日常调用无需先执行 `gpu_prepare`。已部署的项目在 `gpu_probe` 和 `gpu_status` 中返回 `active_release_id`。SSH 请求压缩，仍校验主机密钥。

用 `gpu_submit` 提交 `queue_id`、`job_id`、参数数组 `command`、`cwd`、`memory_mib`、`host_memory_mib`、`max_runtime_seconds`、`resume` 和 `disk`。默认在所选 GPU 的核准额度内共享。命令完成 STOP、完整断点和退出码 75 的验证后，声明 `resume.stop_protocol: checkpoint_exit_75`。需要空卡独占时，明示 `resume.enabled: false`。缺少选择或共享协议会在提交阶段拒绝。队列的 `allow_external: false` 将共享限制为受协调的作业。多卡要求已有显存切分、声明卡数、逐卡额度和兼容型号。

多项任务先与 AI 核对依赖、共用输出和各自的资源预算。使用已确认的 `queue_id` 调用 `gpu_plan`，每项提交 `job` 和 `depends_on`，独立任务填 `[]`。`ready` 给出当前建议一起提交的组合、GPU 和准入显存，`waiting` 给出等待原因。先在原授权内提交 `ready` 作业。只缺资源的独立作业可在首批运行后排队，由 worker 填补释放的空档。有依赖的作业在前置任务成功后重新规划。实际启动前重新检查资源和租约。

规划会比较约束优先、小任务优先和有限种将大任务后移的顺序，优先多排任务，同数量时优先覆盖更多显存需求。结果是建议，不保证全局最优，也不预留资源或提交新作业。

日常查进度可给 `gpu_status` 传 `compact: true`。简报保留任务、状态、尝试次数、原因和可用的 GPU 与版本信息。诊断或恢复前按 `job_id` 查询，省略 `compact` 以读取完整记录。

`gpu_status` 的 `active_release_id` 表示服务器项目的当前发行，`worker_release_id` 表示各 worker 实际使用的发行。也可查询原 `job_id`、`request_id`、`attempt`、停止与退出回执。需要人工确认时，有证据的未启动提交可在授权后用 `gpu_recover` 的 `attempt: 0` 接回。部分旧版资源停止须人工确认匹配的 STOP、退出码 75、同次断点和剩余时间。重发确认返回原恢复回执。未知中断和真正超额须核查。

可选 `job.gpu_memory_pool_mib_per_gpu` 按分配顺序指定每卡正整数 MiB，各卡上限为声明峰值。单卡提供一项。准入后，配合的训练程序从 `GPU_BACKFILL_GPU_MEMORY_POOL_MIB_PER_GPU` 读取 JSON 数组，在原进程内预热并重用分配。实际使用量计入原预留，共享租约账本沿用现有格式。

在 GPU 型号和容量相同的队列中，单卡断点作业可用 `job.memory_estimate: {workload_key, observed_peak_mib?}` 启用实测估算。负载识别码应覆盖模型、批量、精度、数据形状和运行时。可选峰值是 GPU 上整个作业进程组实测的 MiB。MCP 也会复用相同负载和所选硬件的已完成作业峰值。估算加入 25% 或 256 MiB 的较大余量，向上取整到 256 MiB，并受 `memory_mib` 上限约束。缺少实测时采用授权上限。用量超过估算时，worker 请求保存断点，并在保存期间继续监控硬上限。用量在硬上限内，并有同次尝试的完整 exit 75 断点、剩余重试额度和足够运行时间时，才会扩大预留并重新准入。`gpu_status` 会显示估算、依据和实测峰值。

首次缺少可信峰值时，用现有工具单独提交经过授权的试跑。

1. 先用 `gpu_status` 核对同一负载识别码和所选 GPU 硬件上的可信完成记录。缺少记录时，由用户明确批准试跑命令、GPU 选择、时限、显存、主机内存和磁盘额度。试跑使用正式作业的模型、批量、精度、运行时和最大输入形状，完成首次优化器更新及其他显存峰值阶段后才能报成功。
2. 用 `gpu_submit` 提交独立的 `job_id`、获准的试跑 `command`、隔离的输出和断点、`resume: {stop_protocol: "checkpoint_exit_75", max_restarts: 0}` 和 `memory_estimate: {workload_key}`。没有历史量测的试跑按已授权的 `memory_mib` 上限预留。
3. 用 `gpu_status` 核实状态为 `completed`、`last_attempt.returncode` 为 `0`、`last_attempt.reason` 为 `null`，并确认试跑覆盖指定阶段。读取正数 `gpu_memory.observed_peak_mib`，即同一采样中所选卡上的作业 Linux 进程组显存合计峰值。阶段短于 worker 默认的 5 秒采样间隔时，使用重复执行的 `nvidia-smi --query-compute-apps=gpu_uuid,pid,used_gpu_memory --format=csv,noheader,nounits` 独立验证。用运行中作业的 `target_pid` 和 `ps -o pgid= -p <pid>` 核对进程组，只累加该组用量。
4. 正式作业沿用负载识别码，以验证后的峰值填写 `job.memory_estimate.observed_peak_mib`，由估算器应用现有余量和硬上限。量测或阶段未核实时省略该字段，缺少可信历史时按已授权上限预留。估算作业的自动重试须有同次尝试的有效断点、正常 `exit 75`、剩余时限和重试额度。

准入优先填入能容纳需求的最小显存空档，UUID 锁繁忙时尝试其他已批准的卡。多卡须获得全部租约并通过重新采样才启动。显存余量只控制准入，运行中的任务按自身实际显存核对额度，外部用量上升时继续持有原租约。运行中的 worker 在资源采样前后以共享锁读取租约账本。锁暂忙、账本在采样中变动或采样中的进程刚退出时，下一轮重新巡检。连续 120 秒仍无法验证时，按 STOP 协议停止本次尝试。账本损坏或有效采样确认资源超限时直接触发停止流程。任务准入和磁盘额度更新使用独占锁。

磁盘必须提供 `job.disk`，例如 `{paths: ["/project/run-output"], growth_mib: 512, checkpoint_mib: 256, safety_mib: 128}`，所需额外空闲为三项之和，即 896 MiB。提交前按实际任务、完整断点代数/临时副本、结果/日志/缓存增长和停止宽限期核算；已有文件不重复计入新增需求。没有统一 12 GiB 或省略时 1 MiB 的默认值。`paths` 为现存、独享且不重叠的任务写入目录；协调目录由调度器管理。首版需同一可验证 ext2/ext3/ext4/tmpfs 文件系统及已有 `findmnt`，不支持配额、链接或嵌套挂载。

动态适配从 `GPU_BACKFILL_HELPER_DIR` 加载 `disk.py`，使用 `DiskBudget.from_environment().reserve(growth_mib, checkpoint_mib, {"step": n, "files": [绝对输出文件路径]})` 等待确认后再做超出旧额度的写入。`files` 提供仍存在的累计兑现输出凭据；只按核实的实际分配块减额，稀疏长度、硬链接和外部文件不抵扣。检查点 helper 在写新载荷前核对并申请所需保存额度；拒绝/超时不能继续该次写入，适配器须处理拒绝并沿 STOP 协议保存让路。保存额度缺少更小未来状态的证明时不减额。未接运行报告的任务按自身声明峰值预留，不能声称自动缩减。状态显示有效分项、依据概要、序号及空闲/总预留；5.2.0 使用新状态版本，旧字段/旧协调根明确拒绝，升级须另行核验全部 consumer 和完整断点后交接，不热改或收养旧 worker。

主机 RAM 准入用 `MemAvailable` 核算新任务额度、现有租约未使用的预留和 256 MiB 紧急下限。只有与租约及 PID 启动身份匹配的进程组首进程，且两次采样均确认的常驻匿名内存才抵扣预留。旧 worker、文件映射及无法验证的用量按原额度保留。`gpu_plan.host_memory` 和 `last_admission_sample.host_memory` 可核对准入计账。运行中按进程组的比例常驻内存（PSS）核查硬上限，`last_host_sample` 记录实测。可用 RAM 耗尽或持续 15 秒低于 256 MiB 时，走独立的紧迫停止流程。强制退出和前次尝试的断点不能触发自动重试。

共享任务可提供 `job.host_memory_estimate: {workload_key, calibration?}`。负载键须涵盖模型、数据形状、运行环境和并行方式。另行授权的试跑可加 `calibration: true`，以原 RAM 硬上限运行。用 `DiskBudget.reserve` 在代表性阶段提交正进度回执，并让 worker 在回执写入后采样。可复用证据须来自同负载及所选硬件的首个尝试，并具备真实进程组 PSS、相符的进度回执及正常退出。

估算在有效峰值上加 25% 或 256 MiB 的较大值，向上取整至 256 MiB，受 `host_memory_mib` 限制。缺少证据、零重试和最后一次尝试按硬上限准入。`gpu_status` 的 `host_memory` 显示依据峰值、预留和实测，`last_admission_sample` 显示驻留抵扣。`host_memory_estimate_exceeded` 停存期间仍检查硬上限。只有同次 STOP、有效断点、退出码 75 及原有剩余预算同时满足时，才以原硬上限续跑。

支持恢复的任务需通过 STOP 文件、checkpoint 目录、请求/attempt 身份及 resume 路径协作；完整保存后以退出码 75 让路。多卡任务自行保证全部 rank 一致保存，内容完整性校验不证明训练状态语义完整。`gpu_status` 查询状态，`gpu_cancel` 只取消自己的指定任务，`gpu_queue_control` 暂停/恢复队列；暂停阻止新启动，外部任务不被停止。队列、日志和断点持久化，关闭聊天或 SSH 断连后继续后台执行；worker 被硬杀或服务器重启后需核验，不静默从零重训。

`command[0]` 须是现有可执行文件的绝对路径，Python 任务使用项目既有解释器。适配任务从 `GPU_BACKFILL_HELPER_DIR` 调用 `Checkpoint.from_environment()`、`load_bytes()`、`save_bytes(payload, {"step": n})` 和 `exit_if_requested(save_callback)`。任务自行保存和恢复模型、优化器、数据游标等全部状态。共享 `resume` 可指定 `grace_seconds`（1–600）和 `max_restarts`。多卡用探测清单中不重复的完整型号填入 `multi_gpu.compatible_models`。

验证证据须区分仓库静态合同、隔离 Linux 测试、真实宿主加载和真实 GPU 行为；前两层通过不代表后两层已验证。

### 4.1 Claude Code

在 Claude Code 会话内运行：

```text
/uxu-code:help
```

看到命令目录和简体中文指南路径，即表示插件入口可用。

### 4.2 Codex CLI

在 Codex 中运行：

```text
@help
```

看到命令目录和简体中文指南路径，即表示插件入口可用。

### 4.3 OpenClaw

启动新的 OpenClaw 会话，并确认目标 workspace 已加载安装后的 `AGENTS.md`、`SOUL.md` 和 `IDENTITY.md`。如文件未加载，请先核对安装时使用的 workspace 路径。

## 5. 推荐工作流

当范围或验收标准仍需明确时，先运行 `spec`；要求已经足够清楚时，可以直接进入 `plan`：

```text
[需要时先运行 spec] → plan → build → review → simplify → ship
```

方括号表示一个可选阶段，不是命令的一部分。常用选择：

| 任务 | 推荐流程 |
|---|---|
| 新功能或高影响修改 | `spec → plan → build → review → simplify → ship` |
| 要求清楚、验收标准明确 | `plan → build → review → simplify → ship` |
| 已观察到错误 | `debug → review → ship` |
| 只需独立检查现有改动 | `review` 或 `test` |

对于普通计划或执行策略为 `serial` 的计划，一次 `build` 默认只完成下一个待办，便于检查和回滚。只有计划稳定、验收标准明确、自动化测试可靠、用户明确允许连续执行且任务可独立回滚时，才使用 `/uxu-code:build auto` 或 `@build auto`。

`plan fast` 只有在 `fast` 是精确小写首参数时启用安全并行规划；它不会强制并行，也不会绕过规格充分性或批准门禁。

批准后的 `work-products/plan.md` 保持不可变，`work-products/todo.md` 是唯一原子执行状态账本。

部分完成波次重入不会重跑已完成任务；默认 `build` 只执行下一安全波次，只有 `build auto` 可跨波继续。

不存在 `build fast`。

普通规格或计划只需对当前唯一、已展示的候选作出明确自然语言批准，例如“批准当前计划”；用户无需查看、复制或复述任何内部标识。

系统会保存当前文件的精确原始字节并进行流式逐字节比较；发生漂移、目标冲突或多候选时会展示可读差异并重新请求普通自然语言批准。

普通批准不会自动运行下一个命令，也不授权 `build auto`、提交、推送、联网、付费、训练、外部写入、发布或部署。

只有已批准项目规格直接枚举的高风险 `action_id` 才可保留其 exact-set 授权；普通批准既不能替代它，也不能扩大其范围。

## 6. 命令参考

### 6.1 核心工作流

| 用途 | Claude Code | Codex | 你会得到什么 |
|---|---|---|---|
| 定义规格 | `/uxu-code:spec <需求>` | `@spec <需求>` | 目标、范围、约束、风险和验收标准 |
| 制定计划 | `/uxu-code:plan` | `@plan` | 按依赖排序、可独立验证的任务 |
| 实施任务 | `/uxu-code:build` | `@build` | 下一个完整切片及测试证据 |
| 修复故障 | `/uxu-code:debug <问题>` | `@debug <问题>` | 复现、根因、最小修复和回归证据 |
| 设计或运行测试 | `/uxu-code:test` | `@test` | 测试范围、结果和证据边界 |
| 评审改动 | `/uxu-code:review` | `@review` | 按严重性排序的问题和建议 |
| 降低复杂度 | `/uxu-code:simplify` | `@simplify` | 行为不变的简化及验证结果 |
| 检查发布就绪 | `/uxu-code:ship` | `@ship` | Blocker、Recommended、Acknowledged 和 GO／NO-GO |

### 6.2 辅助命令

| 用途 | Claude Code | Codex | 你会得到什么 |
|---|---|---|---|
| 查看帮助 | `/uxu-code:help` | `@help` | 命令目录、流程和指南路径 |
| 选择模式 | `/uxu-code:mode full` | `@mode full` | 当前实现与输出策略 |
| 重新定义问题 | `/uxu-code:reframe` | `@reframe` | 从第一性原理重建目标、约束和解空间，并设计能推翻新模型的实验 |
| 审计复杂度 | `/uxu-code:audit` | `@audit` | 可删除、复用或替换的候选项 |
| 盘点技术债 | `/uxu-code:debt` | `@debt` | 债务边界和升级条件 |
| 生成提交信息 | `/uxu-code:commit` | `@commit` | 基于真实差异的提交建议 |
| 压缩上下文文件 | `/uxu-code:compress <file>` | `@compress <file>` | 保留技术标记、可恢复的精简结果 |
| 查看可验证指标 | `/uxu-code:stats` | `@stats` | 来源、范围和可计算指标 |
| 查看当前状态 | `/uxu-code:status` | `@status` | 模式、任务进度、验证和门禁状态 |
| 整理错放的过程文件 | `/uxu-code:clean` | `@clean` | 零写入预览、移动与引用／ignore 变化 |

在 Codex 中，可单独选择并发送 UXUCode 的 `status` 技能，也可输入 `@status`。两种方式都读取同一份只读状态。项目没有有效进度记录时仍显示模式，其余字段显示 `unknown`。如果整个状态不可用，请检查插件的 `UserPromptSubmit` 是否已启用并受信任，重开会话后从当前版本的菜单重新选择。

`clean` 不是删除命令。无参数调用只生成零写入预览；检查完整映射、引用和仓库 `.gitignore` 变化后，只有 `/uxu-code:clean apply` 或 `@clean apply` 才会执行。测试命名只用于跨语言发现候选，不证明归属；未获固定历史映射或 `work-products/clean-migration.json` 中精确条目授权的产品原生测试保留原位。该版本 1 清单的每项必须显式声明 `source`、`target`、`tracking` 和 `rewritePolicy`。
扫描会跳过任意层级的依赖、版本控制与 `__pycache__` 目录。

`tracking` 的 `tracked`／`local` 决定目标应保持可跟踪还是本地忽略；`rewritePolicy` 的 `references`、`preserve-content` 和 `mutable-patch` 分别允许安全引用改写、要求逐字节保持内容、或仅允许改写显式授权的 `.patch`／`.diff` 统一 diff 路径。已识别校验清单会保护绑定内容，策略不兼容或校验失败时停止。其他层级的 `<prefix>/work-products/tests/<rest>` 会归一到根级 `work-products/tests/<prefix>/<rest>`，且只移除与根级规范精确同构的非根级 ignore 规则族；相邻注释、部分匹配和其他规则保持不变。

根级 `tasks/` 会先完整核对；存在未映射条目时返回 `BLOCKED` 并保留该目录。重复目标、目标祖先链接／逃逸、缺少路径结构证据的裸字符串或无法安全改写也会在任何写入前返回 `BLOCKED`。`version: 2` 报告以 `preservedProductFiles`、`unclassifiedLegacyFiles`、`integrityProtectedFiles` 和 `inactiveManifestEntries` 区分保留、未分类、完整性保护及已满足／非活动清单项；无需整理时返回 `NO_CHANGES`。

## 7. 模式选择

| 模式 | 行为 | 建议场景 |
|---|---|---|
| `auto` | 从最小必要验证开始，按风险、失败或证据缺口扩大检查，按需讲解 | 新用户默认 |
| `standard` | 最小正确实现，表达完整而简洁 | 固定简洁风格 |
| `lite` | 保留更多教学解释，只提示更简单方案 | 新仓库、教学、讨论 |
| `full` | 更强地约束复用、范围和可维护性 | 熟悉项目后的常规开发 |
| `ultra` | 更积极地删除无价值复杂度，输出更短 | 明确、低风险的小任务 |
| `off` | 关闭全局简化与压缩策略 | 排查策略影响或特殊任务 |

Claude Code 和 Codex 在启动时读取模式。没有有效配置时使用 `auto`，显式设置的五种固定模式保持不变。可以用 `@mode auto` 或 `/uxu-code:mode auto` 切换，普通请求不需要命令。简单问题直接回答，教学请求保留步骤和示例。选择模式不会启动 `build auto`、更换模型、授权外部操作或增加分类请求。

建议搭配安装 [CodeGraph](https://github.com/colbymchenry/codegraph) 插件。在已有 `.codegraph/` 索引的项目中，已知符号和文件时优先用 `codegraph node SYMBOL --file PATH`，探索调用关系时用 `codegraph_explore` 并从 `maxFiles: 1` 开始。按路径核对同名定义，复用已返回的源码。缺少工具、索引或证据时按需读取原文件。不会自动创建或同步索引。一般对话不查询，实际节省量取决于任务。

从仓库根目录使用 `src/file.js` 这样的相对路径，省略 `./` 和开头的斜线。只需要一个函数且预计会有同名副本时，可以将首次查询的输出传给随插件提供的筛选脚本。它仅保留完全匹配的目标区块并标明定义总数。格式未知、路径有歧义或存在警告时保留原文。分析影响范围或查找所有定义时跳过筛选，并核对回调和动态调用。

在已建立索引的 UXUCode Git 仓库中，可以在 Bash 运行以下示例。核对两个命令的退出状态和返回的路径。

```bash
codegraph node readConfig --file Codex/hooks/hook-state.js |
  node Codex/skills/using-uxucode/scripts/one-definition.js readConfig Codex/hooks/hook-state.js
printf '%s\n' "${PIPESTATUS[@]}"
```

无论选择哪种模式，正确性和安全始终优先。删除、迁移、认证、支付、权限、部署、架构和回滚等高风险场景会恢复完整说明。

## 8. 生成文件位置

UXUCode 将自身生成的过程产物集中放在以下位置：

| 内容 | 默认位置 |
|---|---|
| 规格 | `work-products/SPEC.md` |
| 实施计划 | `work-products/plan.md` |
| 任务清单 | `work-products/todo.md` |
| 调试记录 | `work-products/debug/` |
| 评审报告 | `work-products/reviews/` |
| 发布门禁报告 | `work-products/ship/` |
| 新建测试、测试数据和报告 | `work-products/tests/` |

`work-products/` 中的正式规格、实施计划、任务清单和测试是可进入版本控制的正式项目事实；调试记录、评审报告、发布门禁报告和其他未声明过程文件默认只保留在本地。仓库静态校验通过不代表已安装的插件缓存已经重新加载这些变更。

开发、测试、依赖安装和工具配置先读取项目合同、锁文件与包装脚本，并优先使用项目环境。Python 没有其他明确合同时，使用仓库根目录 `.venv/`，并通过其中的精确解释器运行依赖命令；不得用裸 `pip` 或全局环境掩盖缺失环境。构建、修复、测试或配置请求可授权所需的项目内环境修改；只读请求不得创建环境或安装依赖。任何仓库外环境变更都必须先说明精确命令、目标、项目内方案不可用原因、影响、验证和回滚，再取得明确授权；无法安全创建或修复环境、归属冲突或边界不清时停止。该策略是行为合同，不是系统级沙箱或强制命令拦截器。

`clean apply` 会最小同步仓库自身 `.gitignore`：正式事实保持可跟踪，其他本地过程产物默认忽略，旧根路径规则不保留。用户级 `core.excludesFile` 和仓库 `.git/info/exclude` 只报告影响，不会修改。

产品源码和最终交付物仍使用项目原有位置。任何操作创建的新测试及相关测试产物都必须放入 `work-products/tests/`；测试引用仓库文件时使用从最终位置出发的相对路径，不得写入机器绑定的绝对路径。测试框架、CI 或打包规则中的明确旧路径必须随迁移同步更新。

## 9. 更新、移除与故障排查

### 9.1 更新

先在系统终端更新本地仓库：

```bash
cd UXUCode
git pull --ff-only
```

#### Claude Code

进入 Claude Code 会话后运行：

```text
/plugin marketplace update uxu-code-claude
/plugin update uxu-code@uxu-code-claude
/reload-plugins
```

#### Codex CLI

本地仓库更新后，在系统终端运行 `codex plugin add uxu-code@uxu-code-codex`，再启动新会话。用 `codex plugin list --marketplace uxu-code-codex --json` 核对已安装版本。

若 Hook 显示为已修改，在 Codex 的「设置 → Hooks」中核对本插件的 SessionStart、UserPromptSubmit 和 SubagentStart，选择信任后启动新会话。[Codex Hook 信任说明](https://learn.chatgpt.com/docs/hooks)

#### OpenClaw

在系统终端针对每个目标 workspace 重新运行 `OpenClaw/scripts/install-profile.js`：先使用 `--dry-run` 预览，再使用该 workspace 已选模式执行安装，最后启动新会话。

### 9.2 移除与回滚

Claude Code 和 Codex 请使用各自宿主的插件管理入口移除插件；不要只删除仍被本地 Marketplace 引用的仓库目录。

OpenClaw 移除时，先备份 `AGENTS.md`，再只删除由 UXUCode 标记的成对边界及其内容。需要回滚更新时，核对并恢复同一 workspace 的 `AGENTS.md.uxucode-backup-*`。如果边界缺失、重复、嵌套或顺序异常，请停止操作并查看专项指南。

### 9.3 故障排查

- Claude Code：确认 `/plugin ...` 命令是在 Claude Code 会话内执行，并在安装或更新后运行 `/reload-plugins`。
- Codex：确认命令在仓库根目录执行，克隆目录仍存在，并在安装或更新后重启。
- OpenClaw：确认 `--workspace` 使用绝对路径，先查看 `--dry-run` 输出，再启动新会话。
- Clean：仅在结构化权限错误且宿主提供审批机制时，才会以相同参数最多重跑一次；预览绝不升级为 `apply`。其他 Git 或 ignore 错误继续返回 `BLOCKED`。
- 命令入口不可用时，先重新运行第 4 节的 `help` 验证，再检查宿主插件状态。

## 10. 高级配置

### 10.1 Claude Code 与 Codex 配置

默认配置：

```json
{
  "mode": "auto",
  "language": "auto",
  "compactReview": true,
  "contextCompression": false,
  "mcpDescriptionCompression": false
}
```

Claude Code 与 Codex 在 Windows 使用 `%APPDATA%\uxucode\config.json`，在 macOS/Linux 使用 `~/.config/uxucode/config.json`。项目级状态写入 `.uxucode-state.json`。OpenClaw 不读取这些共享配置或状态文件。

### 10.2 会话状态与输出

会话启动时，Codex 输出 `UXUCODE:<MODE>`，Claude Code 输出 `UXUCode is active in <mode> mode.`。这些信息只确认当前策略模式，不代表任务已完成或测试已通过。使用 `status` 查看任务与门禁状态。

**配对比较任务成本**

向 `@stats` 或 `/uxu-code:stats` 提供一个 UTF-8 JSON 文件。每个 `id` 标识同一任务和重复序号的两次运行。固定宿主、模型、推理档位、工具、任务顺序和缓存条件，并使用相同验收标准。下面是格式示例。

```json
{
  "pairs": [{
    "id": "review-01",
    "baseline": {
      "accepted": true, "costUsd": 0.04,
      "host": "codex/demo", "model": "model-A", "effort": "medium",
      "tools": "review-set", "cache": "cold", "workload": "suite-A/order-1"
    },
    "candidate": {
      "accepted": true, "costUsd": 0.03,
      "host": "codex/demo", "model": "model-A", "effort": "medium",
      "tools": "review-set", "cache": "cold", "workload": "suite-A/order-1"
    }
  }]
}
```

`accepted` 必填。每次运行用字符串记录实测 `host`（含版本）、`model`、`effort`、`tools`、`cache` 和 `workload`（任务夹具、顺序及验收标准）。缺失或不同的条件列入 `unmatchedConditions`，节省比例为 `null`。`costUsd` 使用整次任务实测美元费用，包括失败重试、子代理及额外判断调用。可另外填互不重叠的 `freshInputTokens`、`cacheReadTokens`、`cacheWriteTokens`、`outputTokens`。未知项省略或写 `null`。每组总费用除以其验收通过任务数，得到单位成功任务成本。费用缺失、分母为零或有任务从通过变为失败时，节省比例显示为 `null`。

## 11. OpenClaw

### 11.1 能为使用者带来什么

OpenClaw 安装会把 UXUCode 的范围控制、执行纪律、输出风格和高风险信息保护应用到指定 workspace。新安装默认 `auto`。更新时省略 `--mode` 会保留已选模式，显式传入 `--mode auto` 可切换。不同 workspace 可以选择不同模式。

### 11.2 文件保护与原生控制

安装器只更新 `AGENTS.md` 中由 UXUCode 标记的一段内容，更新前会创建备份。缺少 `SOUL.md` 或 `IDENTITY.md` 时会从模板创建；已有同名文件不会被读取、修改或覆盖。

继续使用 OpenClaw 自带的 `/usage`、`/compact`、`/verbose`、`/reasoning`、`/think` 和 `/model` 控制。UXUCode 不复制这些功能。

### 11.3 详细文档

- 安装、文件保护、更新、移除与回滚：[OpenClaw/README.md](../OpenClaw/README.md)
- 独立评测流程与证据要求：[OpenClaw/evaluation/README.md](../OpenClaw/evaluation/README.md)

## 12. 面向项目维护者的校验附录

### 12.1 统一校验入口

在仓库根目录运行：

```text
node scripts/validate-all.js
```

该入口失败即停，并显示失败步骤。需要进一步定位时，再运行该步骤报告的单项验证器或测试。提交前还应运行项目要求的差异、格式和平台检查。

### 12.2 证据边界

统一入口提供仓库静态校验和本地测试证据，不证明真实 Marketplace 安装、Hook 实际加载或 OpenClaw Gateway 运行正常。发布或合并结论必须明确记录哪些检查已运行、哪些真实宿主验证尚未完成。

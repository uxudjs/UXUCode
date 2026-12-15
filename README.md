# UXUCode

可验证的软件工程工作流，适用于 Claude Code、Codex 和 OpenClaw。Claude Code 与 Codex 也可通过 GPUBackfill 调度经授权的 Linux NVIDIA 作业。

Verifiable software engineering workflows for Claude Code, Codex and OpenClaw, with GPUBackfill job scheduling in Claude Code and Codex.

- [简体中文](#-简体中文)
- [繁體中文](#-繁體中文)
- [English](#-english)

# 🇨🇳 简体中文

## 产品用途

**开发项目时，建议搭配安装 [CodeGraph](https://github.com/colbymchenry/codegraph) 插件。** 已有 `.codegraph/` 索引时，UXUCode 会引导宿主优先查询相关符号与调用者。没有索引也能独立使用，照常查阅源码。在项目根目录运行 `codegraph status` 可检查索引。只有决定为该项目建立索引时，才运行 `codegraph init`。UXUCode 不会代为安装或初始化。

**筛选同名函数副本，工具返回的 token 减少 27.0%**

在 UXUCode 5.12.2 仓库中，用 CodeGraph 1.6.7 按仓库相对路径和函数名查询 220 次。对同一份输出，分别统计原文和启用单函数筛选后的结果。

| 比较项 | CodeGraph 原文 | 经 UXUCode 筛选 | 变化 |
|---|---:|---:|---:|
| 全部 220 次查询的 token | 143,440 | 104,759 | −27.0% |
| 其中 55 次含同名定义的查询 | 64,487 | 25,806 | −60.0% |
| 首次取得完整函数 | 219/220 | 219/220 | 不变 |

47 次排除了其他路径的副本，目标源码和调用信息逐字保留。其余 173 次原样返回，包括仍需补读的一个长函数。

只在预计有同名副本、且只需要其中一个函数时使用。没有副本时，筛选只会增加命令和进程开销。分析跨文件影响时保留全部定义。

按 `o200k_base` 统计首次工具输出，不含命令、提示和补读。未证实整个任务能省下相同比例的 token 或减少返工。

筛选示例见使用指南第 7 节。 [复现测试 `measure-codegraph.py --definitions`](https://github.com/uxudjs/UXUCode/blob/main/work-products/tests/measure-codegraph.py)

范围待明确时可用 `spec`，需求已经清楚时，也可以直接进入 `plan`。实施用 `build`，按需使用 `debug`、`test`、`review` 和 `ship`。正式过程文件和测试归入 `work-products/`，产品文件使用项目原有位置。

规格、计划、任务清单和持久测试是可进入版本控制的正式项目事实，调试记录和其他未声明过程文件默认只保留在本地。仓库静态校验通过不代表已安装的插件缓存已经重新加载。

先使用项目环境。有 Python 合同就遵守合同，否则使用仓库 `.venv/` 的解释器。只读请求不会创建环境或安装依赖，仓库外环境变更需要明确授权。该行为合同不是系统级沙箱。

`/uxu-code:clean` 和 `@clean` 默认零写入预览，明确传入 `apply` 才整理获准的过程文件。它不是删除命令。跨语言命名只用于发现候选，不证明归属，扫描排除依赖目录。重复目标、目标祖先链接和路径不明的裸字符串会返回 `BLOCKED`。`work-products/clean-migration.json` 使用 `preserve-content` 或 `mutable-patch`，`report v2` 的 `preservedProductFiles` 记录保留的产品文件。

## 选择宿主

| 宿主 | 支持范围 | 来源 |
|---|---|---|
| Claude Code | 插件命令、Hook、GPUBackfill MCP | [Claude](Claude/) |
| Codex CLI | 插件命令、Hook、GPUBackfill MCP | [Codex](Codex/) |
| OpenClaw | 工作区策略与模板 | [OpenClaw](OpenClaw/README.md) |

## 快速安装

在系统终端克隆仓库。GPUBackfill 客户端需要 Node.js 20+。

```bash
git clone https://github.com/uxudjs/UXUCode.git
cd UXUCode
```

### Claude Code

在系统终端运行 `claude`。进入 Claude Code 会话后执行：

```text
/plugin marketplace add ./Claude
/plugin install uxu-code@uxu-code-claude
/reload-plugins
```

### Codex CLI

在系统终端运行以下命令，然后启动新会话。

```powershell
codex plugin marketplace add ./Codex
codex plugin add uxu-code@uxu-code-codex
```

### OpenClaw

在系统终端、UXUCode 仓库根目录中，把占位文字替换为目标工作区的绝对路径，先预览再安装。

```powershell
node OpenClaw/scripts/install-profile.js --workspace "<请替换为OpenClaw工作区绝对路径>" --dry-run
node OpenClaw/scripts/install-profile.js --workspace "<请替换为OpenClaw工作区绝对路径>"
```

## 第一次使用与验证

在 Claude Code 或 Codex 中直接说「只审查这次修改，别改文件」即可。启动时载入的规则会提示模型按意图选择流程。日常使用无需输入命令。

新安装默认使用 `auto`。先做最小必要检查，失败或证据不足再扩大验证，遇到风险会交代完整细节。更新保留原模式。要切换，在 Codex 输入 `@mode auto`，在 Claude Code 输入 `/uxu-code:mode auto`。切换不会启动构建或更换模型。普通消息不会逐条追加路由提示。

### Claude Code

在会话里运行 `/uxu-code:help`，确认命令目录已载入。

### Codex CLI

在会话里运行 `@help`。用 `codex plugin list --marketplace uxu-code-codex --json` 核对启用状态和版本。

### OpenClaw

启动新的 OpenClaw 会话，确认工作区加载了 `AGENTS.md`、`SOUL.md` 和 `IDENTITY.md`。

## GPUBackfill

直接说「沿用已授权的 `train` 队列，比较 A 和 B 能否并行，先别提交新作业」。无需记住工具名。

新版 MCP 下次访问已部署的项目时会自动同步，正在运行的 worker 保持原版本。`gpu_probe` 和 `gpu_status` 可接续已授权且有恢复凭据的旧作业。日常进度可用 `compact: true`，诊断或恢复前用 `job_id` 查看完整状态。

1. 确认 Linux NVIDIA 主机、协调根目录、现有 Python 的绝对路径和获准的命令。远端在 `target` 中填已配置的 SSH `host`。AI 用 `gpu_probe` 展示设备。只有用户授权的特定队列仍在 `confirmed_queues` 中且未暂停时，才沿用该队列。首次选卡或硬件变化时由用户选择 GPU，再把 UUID、`inventory_id` 和 `selection_confirmed: true` 交给 `gpu_create_queue`。
2. 共用作业在所选卡的显存、主机内存、磁盘和租约均允许时准入。应用应能处理 STOP、完整落盘、以 `exit 75` 退出，并从原断点恢复。经验证后传 `resume.stop_protocol: checkpoint_exit_75`。只有手动断点的命令可明确用 `resume.enabled: false` 等待空闲独占卡。提交须声明显存上限、主机内存上限、时限、重试次数与独占写入目录的磁盘预算。

**空白合成项目。** 在 Linux 主机准备已有 Python 的项目和独立输出目录。替换示例路径和预算，保留实际获准的参数。样例以整轮为提交单位，保留可核对重复计算成本的 `work.jsonl`，并以独占创建保护最终 `result.json`。代码通过 `GPU_BACKFILL_HELPER_DIR` 加载断点 helper，并在 STOP 时以 75 退出。可在经授权的隔离试跑中请求取消，核对其 STOP、断点和退出回执，再提交新的正式作业。样例使用合成计算，其资源数值仅供练习。

```bash
mkdir -p /srv/gpu-demo/output
cp work-products/tests/fixtures/gpu-backfill-rounds.py /srv/gpu-demo/rounds.py
```

下面是 `gpu_submit` 的参数。先按上面的步骤创建 `demo` 队列。

```json
{
  "target": {"root": "/srv/gpu-demo", "python": "/srv/gpu-demo/.venv/bin/python"},
  "queue_id": "demo",
  "job": {
    "job_id": "rounds-001",
    "command": ["/srv/gpu-demo/.venv/bin/python", "/srv/gpu-demo/rounds.py", "/srv/gpu-demo/output", "4", "2"],
    "cwd": "/srv/gpu-demo",
    "memory_mib": 4096,
    "host_memory_mib": 128,
    "max_runtime_seconds": 180,
    "resume": {"stop_protocol": "checkpoint_exit_75", "grace_seconds": 15, "max_restarts": 1},
    "disk": {"paths": ["/srv/gpu-demo/output"], "growth_mib": 8, "checkpoint_mib": 2, "safety_mib": 4}
  }
}
```

显存未知时可按已核准的 `memory_mib` 提交，也可独立授权相同模型、批量、精度和最大输入形状的限时试跑，覆盖首次优化器更新及峰值阶段。用 `gpu_status` 核对成功完成的 NVIDIA 进程组峰值，将同一负载和硬件的峰值写入 `memory_estimate.observed_peak_mib`，并设置 `workload_key`。相符的成功记录也可复用，估算和硬上限分别核算。

宿主加载新版 MCP 后，下次调用已有项目时自动同步服务器脚本。运行中的 worker 继续原任务。任务能证明尚未启动，或具备同一次尝试的 STOP 回执、退出码 75 和有效断点时，在原授权与预算内自动接回。

多项作业可先用 `gpu_plan` 在已确认的队列上规划。`jobs` 中每项提供与上例相同结构的 `job` 和 `depends_on`，独立作业填 `[]`。告诉 AI 各项依赖与共用输出，再按 `ready` 提交获准的并行作业。主机 RAM 准入只抵扣能验证的已驻留匿名内存，其他用量保留原预留。

主机 RAM 可选 `host_memory_estimate.workload_key`，复用同负载及硬件的可信进程组 PSS。明确授权的校准填 `calibration: true`，按 `host_memory_mib` 硬上限运行，并在代表阶段提交正进度的 `DiskBudget.reserve` 回执。缺少可复用量测或重试额度时按硬上限准入。超出预估后，只有同次 STOP、有效断点和退出码 75 都成立且预算充足时，才按原硬上限续跑。

| 状态 | 如何查看 |
|---|---|
| `waiting`、`waiting_resume` | 查看 `reason` 区分 RAM、显存和锁忙。`last_admission_sample` 带有最近有效检查的时间，`last_attempt` 保存上一尝试的退出回执。控制端断线后，Linux worker 继续排队和执行。 |
| `running`、`stopping` | 核对尝试、预算和 `worker_release_id`。`gpu_status.active_release_id` 显示服务端当前发行。 |
| `completed`、`failed`、`cancelled` | 读取结算回执。实际超出显存硬上限和取消都会终止自动续跑。 |
| `needs_verification` | 核对停止原因、原请求和租约。经证据确认的未启动提交可用 `gpu_recover` 的 `attempt: 0`，已有尝试则须核对 STOP、退出码和完整断点。恢复须有明确授权。 |

准入按活跃额度保留 RAM。运行中的新作业按其进程组 PSS 核对主机上限，普通波动只影响新准入。可用 RAM 为零，或连续 15 秒低于 256 MiB，触发整机紧迫停止。共享作业仅在有同一次有效断点、受控 STOP 与 `exit 75`、剩余时限及重试额度时自动续跑。遇到 `request_state: unknown` 先用原 `job_id` 查询 `gpu_status`。

## 更新

```bash
git pull --ff-only
```

### Claude Code

进入 Claude Code 会话后执行：

```text
/plugin marketplace update uxu-code-claude
/plugin update uxu-code@uxu-code-claude
/reload-plugins
```

### Codex CLI

在系统终端更新并核对版本。如 Codex 提示 Hook 待信任，请先审阅并确认。新开会话后输入 `@status`，或在技能菜单中单独选择 UXUCode 的 `status` 并发送。首行以 `[UXUCODE:AUTO]` 开头即表示已启用 `auto`。若仍显示 `ULTRA`，说明升级保留了原选择。切换方法见「第一次使用与验证」。

```powershell
codex plugin add uxu-code@uxu-code-codex
codex plugin list --marketplace uxu-code-codex --json
```

### OpenClaw

重新运行 `OpenClaw/scripts/install-profile.js`，先用 `--dry-run` 检查。更新时省略 `--mode` 即可保留工作区已选模式。

## 完整指南

[查看完整简体中文使用指南](docs/USAGE.zh-CN.md) · [储存库验证](#repository-checks)

## 致谢

- [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail)
- [JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman)
- [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills)
- [multica-ai/andrej-karpathy-skills](https://github.com/multica-ai/andrej-karpathy-skills)
- [microsoft/TokenEconomizer](https://github.com/microsoft/TokenEconomizer)

# 🇹🇼 繁體中文

## 產品用途

**開發專案時，建議搭配安裝 [CodeGraph](https://github.com/colbymchenry/codegraph) 外掛。** 已有 `.codegraph/` 索引時，UXUCode 會引導宿主優先查詢相關符號與呼叫者。沒有索引也能獨立使用，會照常查閱原始碼。在專案根目錄執行 `codegraph status` 可檢查索引。只有決定為該專案建立索引時，才執行 `codegraph init`。UXUCode 不會代為安裝或初始化。

**篩選同名函式副本，工具回傳的 token 減少 27.0%**

在 UXUCode 5.12.2 儲存庫中，用 CodeGraph 1.6.7 依儲存庫相對路徑和函式名稱查詢 220 次。對同一份輸出，分別統計原文和啟用單一函式篩選後的結果。

| 比較項目 | CodeGraph 原文 | 經 UXUCode 篩選 | 變化 |
|---|---:|---:|---:|
| 全部 220 次查詢的 token | 143,440 | 104,759 | −27.0% |
| 其中 55 次含同名定義的查詢 | 64,487 | 25,806 | −60.0% |
| 首次取得完整函式 | 219/220 | 219/220 | 不變 |

47 次排除了其他路徑的副本，目標原始碼和呼叫資訊逐字保留。其餘 173 次原樣回傳，包括仍需補讀的一個長函式。

僅在預期有同名副本、且只需要其中一個函式時使用。沒有副本時，篩選只會增加指令和程序開銷。分析跨檔影響時保留全部定義。

以 `o200k_base` 統計首次工具輸出，不含指令、提示和補讀。尚未證實整個任務能省下相同比例的 token 或減少返工。

篩選範例見使用指南第 7 節。 [重現測試 `measure-codegraph.py --definitions`](https://github.com/uxudjs/UXUCode/blob/main/work-products/tests/measure-codegraph.py)

範圍尚待確認時可用 `spec`，需求已經清楚時，也可以直接進入 `plan`。執行時使用 `build`，並按需使用 `debug`、`test`、`review` 和 `ship`。正式過程文件與測試放在 `work-products/`，產品檔案沿用專案原有位置。

規格、計畫、任務清單與持久測試是可納入版本控制的正式專案事實，除錯紀錄與其他未聲明的過程檔案預設只保留在本機。儲存庫靜態驗證通過不代表已安裝的外掛快取已重新載入。

先用專案環境。有 Python 契約就按契約執行，否則使用儲存庫 `.venv/` 內的解譯器。唯讀請求不會建立環境或安裝依賴，儲存庫外環境變更須經明確授權。這項行為契約不是系統級沙箱。

`/uxu-code:clean` 和 `@clean` 預設零寫入預覽，明確傳入 `apply` 才整理獲准的過程檔案。它不是刪除命令。跨語言命名只用於發現候選，不證明歸屬，掃描排除依賴目錄。重複目標、目標祖先連結與路徑不明的裸字串會回傳 `BLOCKED`。`work-products/clean-migration.json` 使用 `preserve-content` 或 `mutable-patch`，`report v2` 的 `preservedProductFiles` 記錄保留的產品檔案。

## 選擇宿主

| 宿主 | 支援範圍 | 來源 |
|---|---|---|
| Claude Code | 外掛命令、Hook、GPUBackfill MCP | [Claude](Claude/) |
| Codex CLI | 外掛命令、Hook、GPUBackfill MCP | [Codex](Codex/) |
| OpenClaw | 工作區策略與範本 | [OpenClaw](OpenClaw/README.md) |

## 快速安裝

在系統終端複製儲存庫。GPUBackfill 用戶端需要 Node.js 20+。

```bash
git clone https://github.com/uxudjs/UXUCode.git
cd UXUCode
```

### Claude Code

在系統終端執行 `claude`。進入 Claude Code 工作階段後執行：

```text
/plugin marketplace add ./Claude
/plugin install uxu-code@uxu-code-claude
/reload-plugins
```

### Codex CLI

在系統終端執行以下命令，接著啟動新工作階段。

```powershell
codex plugin marketplace add ./Codex
codex plugin add uxu-code@uxu-code-codex
```

### OpenClaw

把預留文字換成目標工作區的絕對路徑，先預覽再安裝。

```powershell
node OpenClaw/scripts/install-profile.js --workspace "<請替換為OpenClaw工作區絕對路徑>" --dry-run
node OpenClaw/scripts/install-profile.js --workspace "<請替換為OpenClaw工作區絕對路徑>"
```

## 第一次使用與驗證

在 Claude Code 或 Codex 直接說「只審查這次修改，先別改檔」即可。啟動時載入的規則會提示模型依意圖選擇流程。日常使用無需輸入命令。

新安裝預設使用 `auto`。先做最小必要檢查，失敗或證據不足再擴大驗證，遇到風險會交代完整細節。更新保留原模式。要切換，在 Codex 輸入 `@mode auto`，在 Claude Code 輸入 `/uxu-code:mode auto`。切換不會啟動建置或更換模型。一般訊息不會逐則追加路由提示。

### Claude Code

在工作階段執行 `/uxu-code:help`，確認已載入命令目錄。

### Codex CLI

在工作階段執行 `@help`。用 `codex plugin list --marketplace uxu-code-codex --json` 核對啟用狀態與版本。

### OpenClaw

啟動新的 OpenClaw 工作階段，確認工作區已載入 `AGENTS.md`、`SOUL.md` 和 `IDENTITY.md`。

## GPUBackfill

直接說「沿用已授權的 `train` 佇列，比較 A 和 B 能否並行，先別提交新作業」。不用記住工具名稱。

新版 MCP 下次存取已部署的專案時會自動同步，執行中的 worker 保留原版本。`gpu_probe` 和 `gpu_status` 可接續已授權且有恢復憑據的舊作業。平常查進度可用 `compact: true`，診斷或恢復前用 `job_id` 查看完整狀態。

1. 確認 Linux NVIDIA 主機、協調根目錄、既有 Python 的絕對路徑及核准的命令。遠端在 `target` 填入已設定的 SSH `host`。AI 用 `gpu_probe` 展示裝置。只有使用者授權的特定佇列仍在 `confirmed_queues` 中且未暫停時，才沿用該佇列。首次選卡或硬體變動時由使用者選擇 GPU，再把 UUID、`inventory_id` 和 `selection_confirmed: true` 交給 `gpu_create_queue`。
2. 共用作業在所選卡的顯存、主機記憶體、磁碟與租約均許可時准入。應用程式需要處理 STOP、完整落盤、以 `exit 75` 結束，並從原斷點恢復。驗證後傳入 `resume.stop_protocol: checkpoint_exit_75`。只具手動斷點的命令可明示 `resume.enabled: false` 等待空閒卡獨占。提交須聲明顯存上限、主機記憶體上限、執行時限、重試次數，以及獨占寫入目錄的磁碟預算。

**空白合成專案。** 在 Linux 主機準備已具 Python 的專案與獨立輸出目錄。替換範例路徑和預算，使用實際核准的值。範例以整輪為提交單位，把可核對重算成本的紀錄寫入 `work.jsonl`，並以獨占建立保護最終的 `result.json`。程式由 `GPU_BACKFILL_HELPER_DIR` 載入斷點 helper，收到 STOP 時以 75 結束。可在經授權的隔離試跑中請求取消，核對 STOP、斷點與退出回執後，再提交新的正式作業。範例使用合成計算，資源數值供練習。

```bash
mkdir -p /srv/gpu-demo/output
cp work-products/tests/fixtures/gpu-backfill-rounds.py /srv/gpu-demo/rounds.py
```

以下是 `gpu_submit` 的參數。先依上列步驟建立 `demo` 佇列。

```json
{
  "target": {"root": "/srv/gpu-demo", "python": "/srv/gpu-demo/.venv/bin/python"},
  "queue_id": "demo",
  "job": {
    "job_id": "rounds-001",
    "command": ["/srv/gpu-demo/.venv/bin/python", "/srv/gpu-demo/rounds.py", "/srv/gpu-demo/output", "4", "2"],
    "cwd": "/srv/gpu-demo",
    "memory_mib": 4096,
    "host_memory_mib": 128,
    "max_runtime_seconds": 180,
    "resume": {"stop_protocol": "checkpoint_exit_75", "grace_seconds": 15, "max_restarts": 1},
    "disk": {"paths": ["/srv/gpu-demo/output"], "growth_mib": 8, "checkpoint_mib": 2, "safety_mib": 4}
  }
}
```

顯存未知時可按核准的 `memory_mib` 提交，也可單獨授權相同模型、批次、精度與最大輸入形狀的限時試跑，涵蓋首次 optimizer step 和顯存高峰。以 `gpu_status` 核對成功完成的 NVIDIA 程序群組峰值，將同一負載和硬體的峰值填入 `memory_estimate.observed_peak_mib` 並指定 `workload_key`。也能沿用相符的成功紀錄，估算與硬上限分開核算。

宿主載入新版 MCP 後，下次呼叫既有專案時會自動同步伺服器端腳本。執行中的 worker 繼續原工作。工作能證明尚未啟動，或具備同次嘗試的 STOP 回執、退出碼 75 和有效斷點時，會在原授權與預算內自動接回。

多項工作可先用 `gpu_plan` 在已確認的佇列上規劃。`jobs` 中每項提供與上例相同結構的 `job` 和 `depends_on`，獨立工作填 `[]`。告訴 AI 各項依賴與共用輸出，再按 `ready` 提交獲准的並行工作。主機 RAM 准入只抵扣可驗證的已駐留匿名記憶體，其餘用量保留原預留。

主機 RAM 可選用 `host_memory_estimate.workload_key`，重用相同負載與硬體的可信程序群組 PSS。明確授權的校準填 `calibration: true`，按 `host_memory_mib` 硬上限執行，並在代表性階段用 `DiskBudget.reserve` 提交正進度回執。沒有可重用量測或重試額度時按硬上限准入。超出預估後，須有同次 STOP、有效斷點、退出碼 75 及剩餘預算，才會用原硬上限續跑。

| 狀態 | 如何查看 |
|---|---|
| `waiting`、`waiting_resume` | 查看 `reason` 區分 RAM、顯存和鎖忙。`last_admission_sample` 帶有最近有效檢查的時間，`last_attempt` 保存上一次嘗試的退出回執。控制端斷線後，Linux worker 繼續排隊與執行。 |
| `running`、`stopping` | 核對嘗試、預算和 `worker_release_id`。`gpu_status.active_release_id` 顯示伺服器端目前發行。 |
| `completed`、`failed`、`cancelled` | 讀取結算回執。實際超出顯存硬上限與取消均會終止自動續跑。 |
| `needs_verification` | 核對停止原因、原請求與租約。有證據證明從未啟動目標的工作可用 `gpu_recover` 的 `attempt: 0`。已有嘗試須核對 STOP、退出碼與完整斷點。接回須經明確授權。 |

准入按活躍額度保留 RAM。執行中的新作業以程序群組 PSS 核對主機記憶體上限，普通波動只影響新准入。可用 RAM 為零，或持續 15 秒低於 256 MiB，會觸發整機緊迫停止。共用作業只有在具備同次有效斷點、受控 STOP 與 `exit 75`、剩餘時限及重試額度時才自動續跑。遇到 `request_state: unknown`，先以原 `job_id` 查詢 `gpu_status`。

## 更新

```bash
git pull --ff-only
```

### Claude Code

進入 Claude Code 工作階段後執行：

```text
/plugin marketplace update uxu-code-claude
/plugin update uxu-code@uxu-code-claude
/reload-plugins
```

### Codex CLI

在系統終端更新並核對版本。若 Codex 提示 Hook 待信任，請先檢閱並確認。開啟新工作階段後輸入 `@status`，或在技能選單中單獨選取 UXUCode 的 `status` 並送出。首行以 `[UXUCODE:AUTO]` 開頭即表示已啟用 `auto`。若仍顯示 `ULTRA`，表示升級保留了原先的選擇。切換方式請見「第一次使用與驗證」。

```powershell
codex plugin add uxu-code@uxu-code-codex
codex plugin list --marketplace uxu-code-codex --json
```

### OpenClaw

重新執行 `OpenClaw/scripts/install-profile.js`，先用 `--dry-run` 檢查。更新時省略 `--mode` 即可保留工作區已選模式。

## 完整指南

[查看完整繁體中文使用指南](docs/USAGE.zh-TW.md) · [儲存庫驗證](#repository-checks)

## 致謝

- [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail)
- [JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman)
- [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills)
- [multica-ai/andrej-karpathy-skills](https://github.com/multica-ai/andrej-karpathy-skills)
- [microsoft/TokenEconomizer](https://github.com/microsoft/TokenEconomizer)

# 🇺🇸 English

## What It Does

**We recommend installing the [CodeGraph](https://github.com/colbymchenry/codegraph) plugin alongside UXUCode for coding projects.** It is optional. With an existing `.codegraph/` index, UXUCode guides the host to look up specific symbols and callers first. Otherwise it uses regular source lookup. Run `codegraph status` at the project root to check the index. Run `codegraph init` only if you choose to index that project. UXUCode never installs or initializes CodeGraph automatically.

**27.0% fewer output tokens when filtering duplicate function definitions**

We queried 220 functions in the UXUCode 5.12.2 repository by repo-relative path and name using CodeGraph 1.6.7. Each comparison uses the same response before and after applying the single-function filter.

| Metric | Raw CodeGraph | With UXUCode filter | Change |
|---|---:|---:|---:|
| Output tokens across all 220 lookups | 143,440 | 104,759 | −27.0% |
| Of those, 55 lookups with duplicate names | 64,487 | 25,806 | −60.0% |
| Complete function on first lookup | 219/220 | 219/220 | Unchanged |

The filter removed other copies in 47 responses while preserving the target source and call details verbatim. The other 173 responses passed through unchanged, including one long function that still needed a follow-up read.

Use the filter when you expect duplicate names and need just one function. With no duplicates, it only adds command and process overhead. Keep all definitions for impact analysis.

Counts use `o200k_base` for the first tool response only. They exclude commands, prompts and follow-up reads. Total task savings and fewer revisions remain unproven.

See section 7 of the usage guide for an example. [Reproduce with `measure-codegraph.py --definitions`](https://github.com/uxudjs/UXUCode/blob/main/work-products/tests/measure-codegraph.py)

Use `spec` to clarify scope. Or when the request is already clear, you can go directly to `plan`. Use `build` for implementation and `debug`, `test`, `review` and `ship` as needed. Keep workflow files and tests in `work-products/` and product files in their project locations.

Specifications, plans, task lists and durable tests are formal project facts that can be tracked in version control. Debug notes and other undeclared process files remain local by default. Passing repository static validation does not mean the installed plugin cache has reloaded.

Use the project environment. Follow the declared Python toolchain or use the repository's `.venv/` interpreter. A read-only request does not create an environment or install dependencies. An environment change outside the repository needs explicit authorization. This behavior policy is not an operating-system sandbox.

`/uxu-code:clean` and `@clean` preview without writes. The exact `apply` argument organizes authorized workflow files. It is not a delete command. Cross-language naming only discovers candidates; it does not prove ownership. The scan excludes dependency directories. The organizer returns `BLOCKED` for duplicate targets, links in target ancestors and ambiguous bare strings. `work-products/clean-migration.json` uses `preserve-content` or `mutable-patch`, and `preservedProductFiles` in `report v2` records product files kept in place.

## Choose a Host

| Host | Support | Source |
|---|---|---|
| Claude Code | Plugin commands, hooks and GPUBackfill MCP | [Claude](Claude/) |
| Codex CLI | Plugin commands, hooks and GPUBackfill MCP | [Codex](Codex/) |
| OpenClaw | Workspace policy and templates | [OpenClaw](OpenClaw/README.md) |

## Quick Installation

Clone the repository. The GPUBackfill client requires Node.js 20+.

```bash
git clone https://github.com/uxudjs/UXUCode.git
cd UXUCode
```

### Claude Code

In a system terminal, run `claude`. After entering the Claude Code session, run:

```text
/plugin marketplace add ./Claude
/plugin install uxu-code@uxu-code-claude
/reload-plugins
```

### Codex CLI

Run these commands in a system terminal and start a new session.

```powershell
codex plugin marketplace add ./Codex
codex plugin add uxu-code@uxu-code-codex
```

### OpenClaw

Replace the placeholder with your workspace's absolute path. Preview before installing.

```powershell
node OpenClaw/scripts/install-profile.js --workspace "<replace-with-absolute-openclaw-workspace-path>" --dry-run
node OpenClaw/scripts/install-profile.js --workspace "<replace-with-absolute-openclaw-workspace-path>"
```

## First Use and Verification

In Claude Code or Codex, try “Review this change without editing any files.” The startup instructions guide the model to choose a workflow from your request. Commands are optional.

New installations default to `auto`. It starts with a focused check, expands verification on failure or uncertainty, and gives full details for risks. Existing modes stay selected. Use `@mode auto` in Codex or `/uxu-code:mode auto` in Claude Code to switch. This does not start a build or change your model. Ordinary messages receive no per-message routing prompt.

### Claude Code

Run `/uxu-code:help` to check the command catalog.

### Codex CLI

Run `@help`. Use `codex plugin list --marketplace uxu-code-codex --json` to check the enabled version.

### OpenClaw

Start a new OpenClaw session. Confirm that the workspace loaded `AGENTS.md`, `SOUL.md` and `IDENTITY.md`.

## GPUBackfill

Ask “Use my approved `train` queue to check whether A and B can run together. Hold off on new submissions.” No tool names are needed.

The updated MCP automatically synchronizes existing deployments on the next call. Running workers keep their original release. `gpu_probe` and `gpu_status` can resume previously authorized jobs with verified recovery evidence. Use `compact: true` for progress and full `job_id` status for diagnosis or recovery.

1. Confirm the Linux NVIDIA host, coordination root, existing absolute Python path and authorized command. For a remote target, supply its configured SSH `host` in `target`. The AI shows the devices with `gpu_probe`. Reuse only a specifically authorized, unpaused queue listed in `confirmed_queues`. On first use or after a hardware change, have the user select cards and pass their UUIDs, `inventory_id` and `selection_confirmed: true` to `gpu_create_queue`.
2. Shared jobs fit into available GPU memory, host memory, disk and leases on the approved cards. Verify that the task obeys STOP, saves complete state, exits 75 and can restore that state. Declare `resume.stop_protocol: checkpoint_exit_75` after verification. A manual-checkpoint command can explicitly wait for an idle exclusive card with `resume.enabled: false`. Declare GPU and host memory caps, time and retry budgets, and disk budget for exclusive write directories.

**Blank synthetic project.** Prepare a project with an existing Python interpreter and a separate output directory on the Linux host. Substitute your authorized paths and budgets. The sample imports the checkpoint helper from `GPU_BACKFILL_HELPER_DIR`, saves whole rounds on STOP and exits 75. Its `work.jsonl` logs partial work that might be replayed, and it creates `result.json` exclusively. You can cancel a separately authorized trial and check its STOP, checkpoint and exit receipt before submitting the real job. The workload and resource values below are synthetic.

```bash
mkdir -p /srv/gpu-demo/output
cp work-products/tests/fixtures/gpu-backfill-rounds.py /srv/gpu-demo/rounds.py
```

Use these parameters with `gpu_submit` after creating the `demo` queue.

```json
{
  "target": {"root": "/srv/gpu-demo", "python": "/srv/gpu-demo/.venv/bin/python"},
  "queue_id": "demo",
  "job": {
    "job_id": "rounds-001",
    "command": ["/srv/gpu-demo/.venv/bin/python", "/srv/gpu-demo/rounds.py", "/srv/gpu-demo/output", "4", "2"],
    "cwd": "/srv/gpu-demo",
    "memory_mib": 4096,
    "host_memory_mib": 128,
    "max_runtime_seconds": 180,
    "resume": {"stop_protocol": "checkpoint_exit_75", "grace_seconds": 15, "max_restarts": 1},
    "disk": {"paths": ["/srv/gpu-demo/output"], "growth_mib": 8, "checkpoint_mib": 2, "safety_mib": 4}
  }
}
```

For an unknown peak, submit at the authorized `memory_mib` cap or run a separately approved, bounded trial using the same model, batch size, precision and largest input shape. Include the first optimizer step and peak-memory phases. Verify the completed NVIDIA process-group peak with `gpu_status`. Supply it as `memory_estimate.observed_peak_mib` with the same `workload_key` and hardware. Matching successful jobs can also supply history. The estimate and hard cap are enforced independently.

After the host loads the updated MCP, the next call to an existing project synchronizes the server runtime. Running workers continue their jobs. Automatic continuation uses the original authorization and budgets. It requires proof the job never started or a matching STOP record, exit code 75 and a valid checkpoint from the same attempt.

Use `gpu_plan` on the confirmed queue to plan several jobs. Each entry in `jobs` contains a `job` with the same fields as the example above and a `depends_on` list. Use `[]` for independent jobs. Share dependencies and common outputs with the AI, then submit the authorized `ready` group. Host RAM admission credits verified anonymous resident memory against existing reservations.

Use `host_memory_estimate.workload_key` to opt in to host RAM estimates from verified process-group PSS for the same workload and hardware. An approved calibration can set `calibration: true` to start at the `host_memory_mib` cap and report positive progress via `DiskBudget.reserve` after representative work. Admission uses the hard cap when valid measurements or retry budget are unavailable. An estimate overrun can resume at the original cap when a matching STOP, valid checkpoint, exit code 75 and remaining budgets are recorded.

| Status | What to check |
|---|---|
| `waiting`, `waiting_resume` | Check `reason` for RAM, VRAM or lock contention. `last_admission_sample` timestamps the last valid capacity check. `last_attempt` holds the previous exit receipt. The detached Linux worker continues after a disconnect. |
| `running`, `stopping` | Check the attempt, budgets and `worker_release_id`. `gpu_status.active_release_id` shows the current server release. |
| `completed`, `failed`, `cancelled` | Read the settled receipt. A measured hard-cap breach or cancellation ends automatic retries. |
| `needs_verification` | Check the reason, original request and leases. A provably unstarted submission can use `gpu_recover` with `attempt: 0`. A started attempt requires STOP, exit and checkpoint evidence. Recovery requires explicit authorization. |

Admission reserves active jobs’ authorized RAM. Running new jobs are checked against their process-group PSS budget. Ordinary fluctuations affect admission. Zero available RAM or a sustained 15-second drop below 256 MiB triggers a critical host stop. Automatic shared retries need a controlled STOP, an exit-75 checkpoint from the same attempt, and remaining time and retry budgets. If a control call returns `request_state: unknown`, use `gpu_status` with the original `job_id`.

## Updating

```bash
git pull --ff-only
```

### Claude Code

After entering the Claude Code session, run:

```text
/plugin marketplace update uxu-code-claude
/plugin update uxu-code@uxu-code-claude
/reload-plugins
```

### Codex CLI

Update and check the version in a system terminal. If Codex requests hook approval, review the hooks before trusting them. Start a new session and type `@status`, or select the UXUCode `status` skill from the menu and send it on its own. A first line starting with `[UXUCODE:AUTO]` confirms `auto` is active. If it still shows `ULTRA`, the upgrade preserved your selection. See the first-use instructions above to switch.

```powershell
codex plugin add uxu-code@uxu-code-codex
codex plugin list --marketplace uxu-code-codex --json
```

### OpenClaw

Rerun `OpenClaw/scripts/install-profile.js` for the target workspace. Preview with `--dry-run` first. Omit `--mode` on update to keep the workspace’s selected mode.

## Complete Guide

[Read the complete English usage guide](docs/USAGE.en.md) · [Repository checks](#repository-checks)

## Acknowledgements

- [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail)
- [JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman)
- [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills)
- [multica-ai/andrej-karpathy-skills](https://github.com/multica-ai/andrej-karpathy-skills)
- [microsoft/TokenEconomizer](https://github.com/microsoft/TokenEconomizer)

## Repository checks

Run from the root of a Git clone. Release archives omit maintainer checks.

請在 Git 複製的儲存庫根目錄執行。發佈壓縮檔不含維護者檢查程式。

```text
node scripts/validate-all.js
git diff --check
```

The static gate covers both plugins, documentation and the OpenClaw profile. GPUBackfill behavior tests use Linux file locks and synthetic NVIDIA telemetry. The native Codex fixture uses a separate plugin cache. See [GPUBackfill deployment tests](https://github.com/uxudjs/UXUCode/blob/main/work-products/tests/gpu-backfill-deploy.test.js) and [third-party notices](THIRD_PARTY_NOTICES.md).

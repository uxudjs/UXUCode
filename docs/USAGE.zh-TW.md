# UXUCode 使用指南

[返回 README](../README.md)

## 1. 產品定位與適用場景

UXUCode 為 Claude Code 和 Codex 提供同一套軟體工程工作流程，協助你把需求釐清、計畫、實作、除錯、測試、評審、簡化和發佈門禁連成可驗證的過程。兩個宿主使用不同的命令前綴，但任務含義和結果一致。

適合使用 UXUCode 的場景包括：

- 新功能、跨模組修改或驗收標準尚未明確；
- 已有明確要求，需要拆分計畫並逐項實作；
- 已觀察到錯誤，需要先重現再修復；
- 合併或發佈前，需要檢查品質、安全、相容性和復原條件；
- 已驗證功能正確，希望安全地降低複雜度。

如果你也使用 OpenClaw，可以把 UXUCode 的執行與輸出策略套用到指定 workspace。它與 Claude Code、Codex 外掛分別安裝。

## 2. 快速開始

1. 按第 3 節選擇並安裝宿主。
2. 按第 4 節執行最短驗證命令。
3. 在 Claude Code 或 Codex 直接描述任務與限制。需要指定流程時再用第 5 節的命令。

工作階段啟動時，UXUCode 提示模型直接處理簡單請求，其餘依意圖選擇目前需要的技能。一般訊息不會觸發額外的分類請求或追加路由提示。選擇流程不會授予操作權限。

- 「只審查這次改動」只回報問題，保留檔案原樣。
- 「修復這個錯誤並補測試」先重現問題，再做最小修復並驗證。
- 「用最少的實驗檢驗這個假設，先別跑」先列出基準、控制變因和否證條件，等待執行授權。

Claude Code 使用 `/uxu-code:<command>`，Codex 使用 `@<command>`。例如：

```text
/uxu-code:plan
@plan
```

除 `mode` 和 `clean` 外，一般公開命令把命令入口和可選行內參數寫在首行；後續行屬於同一命令的任務正文。路由會保留任務正文內部換行，只移除無意義的首尾空白。

Claude Code 範例：

```text
/uxu-code:audit inspect gates
重點檢查狀態生命週期，
不要修改檔案。
```

Codex 範例：

```text
@audit inspect gates
重點檢查狀態生命週期，
不要修改檔案。
```

`mode` 仍嚴格只接受單行，並且必須只有一個 `auto|standard|lite|full|ultra|off` 參數。`clean` 也嚴格只接受單行：無參數只做零寫入預覽，精確的 `apply` 才會在檢查後執行；兩者都不得附加多行任務正文。

`ship` 只給出合併或發佈就緒結論，不會自行提交、推送或部署。

## 3. 按宿主安裝

先在系統終端複製儲存庫並進入目錄：

```bash
git clone https://github.com/uxudjs/UXUCode.git
cd UXUCode
```

### 3.1 Claude Code

在系統終端、UXUCode 儲存庫根目錄執行：

```bash
claude
```

進入 Claude Code 工作階段後執行：

```text
/plugin marketplace add ./Claude
/plugin install uxu-code@uxu-code-claude
/reload-plugins
```

本機 Marketplace 會引用複製目錄，請保留該目錄。

### 3.2 Codex CLI

在系統終端、UXUCode 儲存庫根目錄執行：

```text
codex plugin marketplace add ./Codex
codex plugin add uxu-code@uxu-code-codex
```

安裝後重新啟動 Codex。本機 Marketplace 會引用複製目錄，請保留該目錄。

### 3.3 OpenClaw

在系統終端、UXUCode 儲存庫根目錄中，把引號內的預留文字替換為目標 workspace 的絕對路徑，先預覽再安裝：

```text
node OpenClaw/scripts/install-profile.js --workspace "<請替換為OpenClaw工作區絕對路徑>" --dry-run
node OpenClaw/scripts/install-profile.js --workspace "<請替換為OpenClaw工作區絕對路徑>"
```

安裝後啟動新的 OpenClaw 工作階段，讓 workspace 檔案重新載入。

## 4. 第一次使用

**GPUBackfill（Codex / Claude Code）**

外掛內建本地 stdio MCP，不新增公開命令。用戶端使用既有 Node.js 20+ 和 OpenSSH；執行端為 Linux + NVIDIA，使用使用者指定的現存絕對 Python 3.8+ 直譯器，僅用標準函式庫，不安裝依賴。每次呼叫傳入 `target: {host?, root, python}`：`host` 是已設定的 SSH 目標，省略時為 Linux 本機；`root` 是現存絕對專案目錄，`python` 是直譯器絕對路徑。保留 SSH 主機金鑰驗證。OpenClaw 不接入此 MCP。

`gpu_probe` 會列出所有 GPU 的序號、UUID、型號、總顯存、閒置顯存、使用率和程序。AI 應展示清單，只有你已授權的特定佇列仍在 `confirmed_queues` 中且未暫停，才可沿用。缺少授權或有歧義時先詢問。首次選卡或硬體變動時由你選擇部分或全部 GPU，全選只涵蓋目前清單中的 UUID。確認後才用 `gpu_create_queue` 提交 `gpu_uuids`、`inventory_id` 和 `selection_confirmed: true`。忙卡可選，准入時等待資源。共用 GPU 的佇列須使用同一伺服器協調根目錄。

宿主載入新版 MCP 後，下次呼叫既有專案會驗證並原子切換該專案 `.gpubackfill/` 的發行版本。已執行的 worker 繼續使用原版本。`gpu_status` 或 `gpu_probe` 可自動接回原生私有協調根中已有授權的舊版工作，前提是能證明目標從未啟動，或具備相符的 STOP、退出碼 75、同次斷點和剩餘預算。未部署的專案仍可唯讀探測。`gpu_prepare` 用於單獨準備發行。日常呼叫無需先執行 `gpu_prepare`。已部署的專案在 `gpu_probe` 和 `gpu_status` 中回傳 `active_release_id`。SSH 會請求壓縮，仍會驗證主機金鑰。

用 `gpu_submit` 提交 `queue_id`、`job_id`、參數陣列 `command`、`cwd`、`memory_mib`、`host_memory_mib`、`max_runtime_seconds`、`resume` 和 `disk`。預設在所選 GPU 的核准額度內共用。命令完成 STOP、完整斷點和退出碼 75 的驗證後，宣告 `resume.stop_protocol: checkpoint_exit_75`。需要閒置卡獨占時，明示 `resume.enabled: false`。缺少選擇或共用協定會在提交階段拒絕。佇列的 `allow_external: false` 將共用限制為受協調的作業。多卡須有既有顯存切分、宣告卡數、逐卡額度與相容型號。

多個任務先和 AI 核對依賴、共用輸出及各自的資源預算。用已確認的 `queue_id` 呼叫 `gpu_plan`，每筆填 `job` 和 `depends_on`，獨立任務填 `[]`。`ready` 是當下建議一起提交的組合，包含建議 GPU 與准入顯存，`waiting` 提供理由。在原授權內先提交 `ready` 作業。只等資源的獨立作業可在首批進入執行後排隊，讓 worker 自行填補釋出的空檔。有依賴的作業等前置作業成功後再規劃。實際啟動前會重新確認資源及租約。

規劃會比較限制較多的任務優先、小任務優先和有限種將大任務後移的順序，優先多排任務，同數量時優先滿足更多顯存需求。結果是建議，不保證全域最佳，也不預留資源或提交新作業。

平常查進度可給 `gpu_status` 傳入 `compact: true`。摘要保留任務、狀態、嘗試次數、原因和可用的 GPU 與版本資訊。診斷或恢復前依 `job_id` 查詢，省略 `compact` 以讀取完整紀錄。

`gpu_status` 的 `active_release_id` 是伺服器專案的目前發行，`worker_release_id` 是個別 worker 實際使用的發行。也可查詢原 `job_id`、`request_id`、`attempt`、停止與退出回執。需要人工確認時，具備證據的未啟動工作可在授權後以 `gpu_recover` 的 `attempt: 0` 接回。部分舊版資源停止須經人工確認相符的 STOP、退出碼 75、同次斷點和剩餘時間。重送確認會回傳原恢復回執。未知中斷與實際超額須核查。

選填 `job.gpu_memory_pool_mib_per_gpu`，依分配順序提供每卡正整數 MiB，各卡上限為宣告峰值。單卡填一項。准入後，配合的訓練程式從 `GPU_BACKFILL_GPU_MEMORY_POOL_MIB_PER_GPU` 讀取 JSON 陣列，在原程序暖機並重用配置。實際用量計入既有預留，共用租約帳本格式相同。

在 GPU 型號和容量相同的佇列中，單卡斷點作業可用 `job.memory_estimate: {workload_key, observed_peak_mib?}` 啟用實測估算。負載識別碼應涵蓋模型、批次、精度、資料形狀與執行環境。選填峰值是整個作業程序群組在卡上實測的 MiB。MCP 也會重用相同負載與所選硬體的已完成作業峰值。估算加入 25% 或 256 MiB 的較大餘裕，向上取整至 256 MiB，並受 `memory_mib` 上限約束。缺少實測時採用授權上限。用量超過估算時，worker 請求儲存斷點，並在儲存期間繼續監控硬上限。用量在硬上限內，並具備同次嘗試的完整 exit 75 斷點、剩餘重試額度和足夠執行時間時，才會擴大預留並重新准入。`gpu_status` 會顯示估算、依據與實測峰值。

首次缺少可信峰值時，用既有工具另外提交經使用者授權的試跑。

1. 先透過 `gpu_status` 核對同一負載識別碼與所選 GPU 硬體的可信完成紀錄。缺少紀錄時，由使用者明確核准試跑命令、GPU 選擇、時限、顯存、主機記憶體和磁碟額度。試跑使用正式作業的模型、批次、精度、執行環境與最大輸入形狀，並完成第一次 optimizer step 和其他顯存峰值階段再回報成功。
2. 用 `gpu_submit` 提交獨立的 `job_id`、已核准的試跑 `command`、隔離的輸出與斷點、`resume: {stop_protocol: "checkpoint_exit_75", max_restarts: 0}` 和 `memory_estimate: {workload_key}`。沒有歷史量測的試跑依核准的 `memory_mib` 上限預留。
3. 用 `gpu_status` 確認狀態為 `completed`、`last_attempt.returncode` 是 `0`、`last_attempt.reason` 是 `null`，並核對試跑已涵蓋指定階段。讀取正值 `gpu_memory.observed_peak_mib`，也就是同一次取樣中，所選卡上的作業 Linux 程序群組顯存合計峰值。階段短於 worker 預設的 5 秒取樣間隔時，使用反覆執行的 `nvidia-smi --query-compute-apps=gpu_uuid,pid,used_gpu_memory --format=csv,noheader,nounits` 獨立驗證。用執行中作業的 `target_pid` 和 `ps -o pgid= -p <pid>` 核對程序群組，只加總同組用量。
4. 正式作業沿用負載識別碼，將驗證後的峰值填入 `job.memory_estimate.observed_peak_mib`，由估算器套用既有餘裕與硬上限。量測或階段覆蓋尚未核實時省略該欄位，缺少可信歷史時依原核准上限預留。估算作業的自動重試須有同次嘗試的有效斷點、乾淨的 `exit 75`、剩餘執行時間和重試額度。

准入優先填入能容納需求的最小顯存空檔，UUID 鎖忙時嘗試其他已核准的卡。多卡須取得全部租約並通過重新取樣才啟動。顯存餘量只控制准入，已執行作業按自身實際顯存用量核對額度，外部用量升高時繼續持有原租約。執行中的 worker 在資源取樣前後以共享鎖讀取租約帳本。鎖暫忙、帳本在取樣中變動或取樣中的程序剛退出時，下一輪重新巡檢。連續 120 秒仍無法驗證時，依 STOP 協定停止本次嘗試。帳本損毀或有效樣本確認資源超限時直接觸發停止流程。作業准入與磁碟額度更新使用獨占鎖。

磁碟必須提供 `job.disk`，例如 `{paths: ["/project/run-output"], growth_mib: 512, checkpoint_mib: 256, safety_mib: 128}`，所需額外空閒為三項之和，即 896 MiB。提交前按實際任務、完整斷點代數/暫存副本、結果/日誌/快取成長和停止寬限期核算；已有檔案不重複計入新增需求。沒有統一 12 GiB 或省略時 1 MiB 的預設值。`paths` 為現存、獨享且不重疊的任務寫入目錄；協調目錄由排程器管理。首版需同一可驗證 ext2/ext3/ext4/tmpfs 檔案系統及已有 `findmnt`，不支援配額、連結或巢狀掛載。

動態適配從 `GPU_BACKFILL_HELPER_DIR` 載入 `disk.py`，使用 `DiskBudget.from_environment().reserve(growth_mib, checkpoint_mib, {"step": n, "files": [絕對輸出檔案路徑]})` 等待確認後再進行超出舊額度的寫入。`files` 提供仍存在的累計兌現輸出憑據；只按核實的實際配置區塊減額，稀疏長度、硬連結和外部檔案不抵扣。斷點 helper 在寫入新內容前核對並申請所需儲存額度；拒絕/逾時不能繼續該次寫入，適配器須處理拒絕並沿 STOP 協議儲存讓路。儲存額度缺少較小未來狀態的證明時不減額。未接執行報告的任務按自身宣告峰值預留，不能宣稱自動縮減。狀態顯示有效分項、依據概要、序號及空閒/總預留；5.2.0 使用新狀態版本，舊欄位/舊協調根明確拒絕，升級須另行核驗全部 consumer 和完整斷點後交接，不熱改或收養舊 worker。

主機 RAM 准入以 `MemAvailable` 核算新作業額度、既有租約尚未使用的預留和 256 MiB 緊急下限。只有符合租約與 PID 啟動身分的程序群組首程序，其兩次採樣都能確認的常駐匿名記憶體才抵扣既有預留。舊 worker、檔案映射及無法驗證的用量按原額度保留。`gpu_plan.host_memory` 和 `last_admission_sample.host_memory` 可核對准入計帳。執行中以程序群組的比例常駐記憶體（PSS）檢查作業硬上限，`last_host_sample` 記錄實測。可用 RAM 耗盡或持續 15 秒低於 256 MiB 時，走獨立的緊迫停止流程。強制終止與前次嘗試的斷點不能觸發自動重試。

共用工作可提供 `job.host_memory_estimate: {workload_key, calibration?}`。工作負載鍵須涵蓋模型、資料形狀、執行環境及並行方式。另行授權的試跑可加 `calibration: true`，以原 RAM 硬上限執行。請讓 `DiskBudget.reserve` 的正進度回執涵蓋代表性階段，並讓 worker 在回執落盤後取樣。可重用的證據須源自同負載及所選硬體的首個嘗試，並有實測程序群組 PSS、相符的進度回執與正常退出。

預估在有效峰值上加 25% 或 256 MiB 的較大值，向上取整至 256 MiB，並受 `host_memory_mib` 限制。缺少證據、零重試和最後一次嘗試按硬上限准入。`gpu_status` 的 `host_memory` 顯示依據峰值、預留和實測，`last_admission_sample` 顯示已駐留抵扣。`host_memory_estimate_exceeded` 停存期間仍檢查硬上限。只有同次 STOP、有效斷點、退出碼 75 及原有剩餘預算都成立時，才會以原硬上限續跑。

支援恢復的任務需透過 STOP 檔案、checkpoint 目錄、請求/attempt 身分及 resume 路徑協作；完整儲存後以退出碼 75 讓路。多卡任務自行保證全部 rank 一致儲存，內容完整性驗證不證明訓練狀態語義完整。`gpu_status` 查詢狀態，`gpu_cancel` 只取消自己的指定任務，`gpu_queue_control` 暫停/恢復佇列；暫停阻止新啟動，外部任務不被停止。佇列、日誌和斷點持久化，關閉聊天或 SSH 斷線後繼續背景執行；worker 被強制終止或伺服器重啟後需核驗，不靜默從零重訓。

`command[0]` 須是現有可執行檔的絕對路徑，Python 作業使用專案既有解譯器。配合的程式從 `GPU_BACKFILL_HELPER_DIR` 呼叫 `Checkpoint.from_environment()`、`load_bytes()`、`save_bytes(payload, {"step": n})` 和 `exit_if_requested(save_callback)`。作業自行保存與恢復模型、最佳化器、資料游標等全部狀態。共用 `resume` 可指定 `grace_seconds`（1–600）和 `max_restarts`。多卡用探測清單中無重複的完整型號填入 `multi_gpu.compatible_models`。

驗證證據須區分儲存庫靜態合約、隔離 Linux 測試、真實宿主載入和真實 GPU 行為；前兩層通過不代表後兩層已驗證。

### 4.1 Claude Code

在 Claude Code 工作階段內執行：

```text
/uxu-code:help
```

看到命令目錄和繁體中文指南路徑，即表示外掛入口可用。

### 4.2 Codex CLI

在 Codex 中執行：

```text
@help
```

看到命令目錄和繁體中文指南路徑，即表示外掛入口可用。

### 4.3 OpenClaw

啟動新的 OpenClaw 工作階段，並確認目標 workspace 已載入安裝後的 `AGENTS.md`、`SOUL.md` 和 `IDENTITY.md`。如檔案未載入，請先核對安裝時使用的 workspace 路徑。

## 5. 推薦工作流程

當範圍或驗收標準仍需明確時，先執行 `spec`；要求已經足夠清楚時，可以直接進入 `plan`：

```text
[需要時先執行 spec] → plan → build → review → simplify → ship
```

方括號表示一個可選階段，不是命令的一部分。常用選擇：

| 任務 | 推薦流程 |
|---|---|
| 新功能或高影響修改 | `spec → plan → build → review → simplify → ship` |
| 要求清楚、驗收標準明確 | `plan → build → review → simplify → ship` |
| 已觀察到錯誤 | `debug → review → ship` |
| 只需獨立檢查現有改動 | `review` 或 `test` |

對於一般計畫或執行策略為 `serial` 的計畫，一次 `build` 預設只完成下一個待辦，便於檢查和復原。只有計畫穩定、驗收標準明確、自動化測試可靠、使用者明確允許連續執行且任務可獨立復原時，才使用 `/uxu-code:build auto` 或 `@build auto`。

`plan fast` 只有在 `fast` 是精確小寫首參數時啟用安全平行規劃；它不會強制平行，也不會繞過規格充分性或核准門禁。

核准後的 `work-products/plan.md` 保持不可變，`work-products/todo.md` 是唯一原子執行狀態帳本。

部分完成波次重入不會重跑已完成任務；預設 `build` 只執行下一安全波次，只有 `build auto` 可跨波繼續。

不存在 `build fast`。

一般規格或計畫只需對目前唯一、已展示的候選作出明確自然語言核准，例如「核准目前計畫」；使用者無需查看、複製或複述任何內部識別碼。

系統會儲存目前檔案的精確原始位元組並進行串流逐位元組比較；發生漂移、目標衝突或多候選時會展示可讀差異並重新請求一般自然語言核准。

一般核准不會自動執行下一個命令，也不授權 `build auto`、提交、推送、連網、付費、訓練、外部寫入、發布或部署。

只有已核准專案規格直接列舉的高風險 `action_id` 才可保留其 exact-set 授權；一般核准既不能取代它，也不能擴大其範圍。

## 6. 命令參考

### 6.1 核心工作流程

| 用途 | Claude Code | Codex | 你會得到什麼 |
|---|---|---|---|
| 定義規格 | `/uxu-code:spec <需求>` | `@spec <需求>` | 目標、範圍、約束、風險和驗收標準 |
| 制定計畫 | `/uxu-code:plan` | `@plan` | 按相依順序排列、可獨立驗證的任務 |
| 實作任務 | `/uxu-code:build` | `@build` | 下一個完整切片及測試證據 |
| 修復故障 | `/uxu-code:debug <問題>` | `@debug <問題>` | 重現、根因、最小修復和回歸證據 |
| 設計或執行測試 | `/uxu-code:test` | `@test` | 測試範圍、結果和證據邊界 |
| 評審改動 | `/uxu-code:review` | `@review` | 按嚴重性排序的問題和建議 |
| 降低複雜度 | `/uxu-code:simplify` | `@simplify` | 行為不變的簡化及驗證結果 |
| 檢查發佈就緒 | `/uxu-code:ship` | `@ship` | Blocker、Recommended、Acknowledged 和 GO／NO-GO |

### 6.2 輔助命令

| 用途 | Claude Code | Codex | 你會得到什麼 |
|---|---|---|---|
| 查看說明 | `/uxu-code:help` | `@help` | 命令目錄、流程和指南路徑 |
| 選擇模式 | `/uxu-code:mode full` | `@mode full` | 目前實作與輸出策略 |
| 重新定義問題 | `/uxu-code:reframe` | `@reframe` | 從第一性原理重建目標、限制條件與解空間，並設計能推翻新模型的實驗 |
| 稽核複雜度 | `/uxu-code:audit` | `@audit` | 可刪除、重用或取代的候選項 |
| 盤點技術債 | `/uxu-code:debt` | `@debt` | 債務邊界和升級條件 |
| 產生提交資訊 | `/uxu-code:commit` | `@commit` | 根據真實差異產生的提交建議 |
| 壓縮上下文檔案 | `/uxu-code:compress <file>` | `@compress <file>` | 保留技術標記、可復原的精簡結果 |
| 查看可驗證指標 | `/uxu-code:stats` | `@stats` | 來源、範圍和可計算指標 |
| 查看目前狀態 | `/uxu-code:status` | `@status` | 模式、任務進度、驗證和門禁狀態 |
| 整理錯放的過程檔案 | `/uxu-code:clean` | `@clean` | 零寫入預覽、移動與引用／ignore 變更 |

在 Codex 中，可單獨選取並送出 UXUCode 的 `status` 技能，也可輸入 `@status`。兩種方式都讀取同一份唯讀狀態。專案沒有有效進度紀錄時仍顯示模式，其餘欄位顯示 `unknown`。若整個狀態無法取得，請確認外掛的 `UserPromptSubmit` 已啟用且受信任，重開工作階段後從目前版本的選單重新選取。

`clean` 不是刪除命令。無參數呼叫只產生零寫入預覽；檢查完整對應、引用和儲存庫 `.gitignore` 變更後，只有 `/uxu-code:clean apply` 或 `@clean apply` 才會執行。測試命名只用於跨語言發現候選，不證明歸屬；未獲固定歷史對應或 `work-products/clean-migration.json` 中精確項目授權的產品原生測試保留原位。該版本 1 清單的每個項目必須明確宣告 `source`、`target`、`tracking` 和 `rewritePolicy`。
掃描會跳過任意層級的依賴、版本控制與 `__pycache__` 目錄。

`tracking` 的 `tracked`／`local` 決定目標應保持可追蹤或本機忽略；`rewritePolicy` 的 `references`、`preserve-content` 和 `mutable-patch` 分別允許安全引用改寫、要求逐位元組保持內容、或僅允許改寫明確授權的 `.patch`／`.diff` 統一 diff 路徑。已識別校驗清單會保護綁定內容，策略不相容或校驗失敗時停止。其他層級的 `<prefix>/work-products/tests/<rest>` 會正規化到根層級 `work-products/tests/<prefix>/<rest>`，且只移除與根層級規範精確同構的非根層級 ignore 規則族；相鄰註解、部分比對和其他規則保持不變。

根層級 `tasks/` 會先完整核對；存在未對應項目時回傳 `BLOCKED` 並保留該目錄。重複目標、目標祖先連結／逃逸、缺少路徑結構證據的裸字串或無法安全改寫也會在任何寫入前回傳 `BLOCKED`。`version: 2` 報告以 `preservedProductFiles`、`unclassifiedLegacyFiles`、`integrityProtectedFiles` 和 `inactiveManifestEntries` 區分保留、未分類、完整性保護及已滿足／非活動清單項目；無需整理時回傳 `NO_CHANGES`。

## 7. 模式選擇

| 模式 | 行為 | 建議場景 |
|---|---|---|
| `auto` | 從最小必要驗證開始，按風險、失敗或證據缺口擴大檢查，按需講解 | 新使用者預設 |
| `standard` | 最小正確實作，表達完整而簡潔 | 固定精簡風格 |
| `lite` | 保留更多教學解釋，只提示更簡單方案 | 新儲存庫、教學、討論 |
| `full` | 更強地約束重用、範圍和可維護性 | 熟悉專案後的一般開發 |
| `ultra` | 更積極地刪除無價值複雜度，輸出更短 | 明確、低風險的小任務 |
| `off` | 關閉全域簡化與壓縮策略 | 排查策略影響或特殊任務 |

Claude Code 和 Codex 在啟動時讀取模式。沒有有效設定時使用 `auto`，明確設定的五種固定模式維持不變。可以用 `@mode auto` 或 `/uxu-code:mode auto` 切換，一般請求無需指令。簡單問題直接回答，教學請求保留步驟和範例。選擇模式不會啟動 `build auto`、更換模型、授權外部操作或增加分類請求。

建議搭配安裝 [CodeGraph](https://github.com/colbymchenry/codegraph) 外掛。在已有 `.codegraph/` 索引的專案中，已知符號和檔案時優先用 `codegraph node SYMBOL --file PATH`，探索呼叫關係時用 `codegraph_explore` 並從 `maxFiles: 1` 開始。按路徑核對同名定義，重用已回傳的原始碼。缺少工具、索引或證據時按需讀取原始檔。不會自動建立或同步索引。一般對話不查詢，實際節省量取決於任務。

從儲存庫根目錄使用 `src/file.js` 這樣的相對路徑，省略 `./` 和開頭的斜線。只需要一個函式且預期會有同名副本時，可以將首次查詢的輸出傳給外掛附帶的篩選程式。它只保留完全符合的目標區塊並標明定義總數。格式未知、路徑有歧義或出現警告時保留原文。分析影響範圍或查找所有定義時跳過篩選，並核對回呼和動態呼叫。

在已有索引的 UXUCode Git 儲存庫中，可以用 Bash 執行以下範例。核對兩個指令的結束狀態和回傳的路徑。

```bash
codegraph node readConfig --file Codex/hooks/hook-state.js |
  node Codex/skills/using-uxucode/scripts/one-definition.js readConfig Codex/hooks/hook-state.js
printf '%s\n' "${PIPESTATUS[@]}"
```

無論選擇哪種模式，正確性和安全始終優先。刪除、遷移、認證、付款、權限、部署、架構和復原等高風險場景會恢復完整說明。

## 8. 產生檔案位置

UXUCode 將自身產生的過程產物集中放在以下位置：

| 內容 | 預設位置 |
|---|---|
| 規格 | `work-products/SPEC.md` |
| 實施計畫 | `work-products/plan.md` |
| 任務清單 | `work-products/todo.md` |
| 除錯記錄 | `work-products/debug/` |
| 評審報告 | `work-products/reviews/` |
| 發佈門禁報告 | `work-products/ship/` |
| 新建測試、測試資料和報告 | `work-products/tests/` |

`work-products/` 中的正式規格、實施計畫、任務清單和測試是可納入版本控制的正式專案事實；除錯記錄、評審報告、發佈門禁報告和其他未聲明的過程檔案預設只保留在本機。儲存庫靜態驗證通過不代表已安裝的外掛快取已重新載入這些變更。

開發、測試、依賴安裝和工具設定先讀取專案合約、鎖定檔與包裝腳本，並優先使用專案環境。Python 沒有其他明確合約時，使用儲存庫根目錄 `.venv/`，並透過其中的精確直譯器執行依賴命令；不得用裸 `pip` 或全域環境掩蓋缺少環境。建置、修復、測試或設定請求可授權所需的專案內環境修改；唯讀請求不得建立環境或安裝依賴。任何儲存庫外環境變更都必須先說明精確命令、目標、專案內方案不可用原因、影響、驗證和復原，再取得明確授權；無法安全建立或修復環境、歸屬衝突或邊界不清時停止。該策略是行為合約，不是系統級沙箱或強制命令攔截器。

`clean apply` 會最小同步儲存庫自身 `.gitignore`：正式事實保持可追蹤，其他本機過程產物預設忽略，舊根路徑規則不保留。使用者層級 `core.excludesFile` 和儲存庫 `.git/info/exclude` 只回報影響，不會修改。

產品原始碼和最終交付物仍使用專案原有位置。任何操作建立的新測試及相關測試產物都必須放入 `work-products/tests/`；測試引用儲存庫檔案時使用從最終位置出發的相對路徑，不得寫入綁定特定機器的絕對路徑。測試框架、CI 或打包規則中的明確舊路徑必須隨遷移同步更新。

## 9. 更新、移除與故障排除

### 9.1 更新

先在系統終端更新本機儲存庫：

```bash
cd UXUCode
git pull --ff-only
```

#### Claude Code

進入 Claude Code 工作階段後執行：

```text
/plugin marketplace update uxu-code-claude
/plugin update uxu-code@uxu-code-claude
/reload-plugins
```

#### Codex CLI

本機儲存庫更新後，在系統終端執行 `codex plugin add uxu-code@uxu-code-codex`，再啟動新工作階段。使用 `codex plugin list --marketplace uxu-code-codex --json` 核對已安裝版本。

若 Hook 顯示為已修改，請在 Codex 的「設定 → Hooks」中核對此外掛的 SessionStart、UserPromptSubmit 和 SubagentStart，選擇信任後啟動新工作階段。[Codex Hook 信任說明](https://learn.chatgpt.com/docs/hooks)

#### OpenClaw

在系統終端針對每個目標 workspace 重新執行 `OpenClaw/scripts/install-profile.js`：先使用 `--dry-run` 預覽，再使用該 workspace 已選模式執行安裝，最後啟動新工作階段。

### 9.2 移除與復原

Claude Code 和 Codex 請使用各自宿主的外掛管理入口移除外掛；不要只刪除仍被本機 Marketplace 引用的儲存庫目錄。

OpenClaw 移除時，先備份 `AGENTS.md`，再只刪除由 UXUCode 標記的成對邊界及其內容。需要復原更新時，核對並還原同一 workspace 的 `AGENTS.md.uxucode-backup-*`。如果邊界缺失、重複、巢狀或順序異常，請停止操作並查看專項指南。

### 9.3 故障排除

- Claude Code：確認 `/plugin ...` 命令是在 Claude Code 工作階段內執行，並在安裝或更新後執行 `/reload-plugins`。
- Codex：確認命令在儲存庫根目錄執行，複製目錄仍存在，並在安裝或更新後重新啟動。
- OpenClaw：確認 `--workspace` 使用絕對路徑，先查看 `--dry-run` 輸出，再啟動新工作階段。
- Clean：僅在結構化權限錯誤且宿主提供核准機制時，才會以相同參數最多重跑一次；預覽絕不升級為 `apply`。其他 Git 或 ignore 錯誤繼續回傳 `BLOCKED`。
- 命令入口不可用時，先重新執行第 4 節的 `help` 驗證，再檢查宿主外掛狀態。

## 10. 進階設定

### 10.1 Claude Code 與 Codex 設定

預設設定：

```json
{
  "mode": "auto",
  "language": "auto",
  "compactReview": true,
  "contextCompression": false,
  "mcpDescriptionCompression": false
}
```

Claude Code 與 Codex 在 Windows 使用 `%APPDATA%\uxucode\config.json`，在 macOS/Linux 使用 `~/.config/uxucode/config.json`。專案層級狀態寫入 `.uxucode-state.json`。OpenClaw 不讀取這些共用設定或狀態檔案。

### 10.2 工作階段狀態與輸出

工作階段啟動時，Codex 輸出 `UXUCODE:<MODE>`，Claude Code 輸出 `UXUCode is active in <mode> mode.`。這些資訊只確認目前策略模式，不代表任務已完成或測試已通過。使用 `status` 查看任務與門禁狀態。

**配對比較任務成本**

向 `@stats` 或 `/uxu-code:stats` 提供一個 UTF-8 JSON 檔。每個 `id` 標示同一任務與重複序號的兩次執行。固定宿主、模型、推理層級、工具、任務順序與快取條件，並使用相同驗收標準。以下是格式範例。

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

`accepted` 為必填。每次執行以字串記錄實測 `host`（含版本）、`model`、`effort`、`tools`、`cache` 和 `workload`（任務樣本、順序與驗收標準）。缺少或不同的條件列入 `unmatchedConditions`，節省比例為 `null`。`costUsd` 使用整次任務實測的美元費用，包含失敗重試、子代理及額外判斷呼叫。可另填互不重疊的 `freshInputTokens`、`cacheReadTokens`、`cacheWriteTokens`、`outputTokens`。未知項目省略或填 `null`。每組總費用除以其通過驗收的任務數，即為單位成功任務成本。費用缺失、分母為零或有任務從通過變成失敗時，節省比例顯示為 `null`。

## 11. OpenClaw

### 11.1 能為使用者帶來什麼

OpenClaw 安裝會把 UXUCode 的範圍控制、執行紀律、輸出風格和高風險資訊保護套用到指定 workspace。新安裝預設 `auto`。更新時省略 `--mode` 會保留已選模式，指定 `--mode auto` 可切換。不同 workspace 可以選擇不同模式。

### 11.2 檔案保護與原生控制

安裝器只更新 `AGENTS.md` 中由 UXUCode 標記的一段內容，更新前會建立備份。缺少 `SOUL.md` 或 `IDENTITY.md` 時會從範本建立；既有同名檔案不會被讀取、修改或覆寫。

繼續使用 OpenClaw 內建的 `/usage`、`/compact`、`/verbose`、`/reasoning`、`/think` 和 `/model` 控制。UXUCode 不複製這些功能。

### 11.3 詳細文件

- 安裝、檔案保護、更新、移除與復原：[OpenClaw/README.md](../OpenClaw/README.md)
- 獨立評測流程與證據要求：[OpenClaw/evaluation/README.md](../OpenClaw/evaluation/README.md)

## 12. 面向專案維護者的驗證附錄

### 12.1 統一驗證入口

在儲存庫根目錄執行：

```text
node scripts/validate-all.js
```

該入口失敗即停，並顯示失敗步驟。需要進一步定位時，再執行該步驟報告的單項驗證器或測試。提交前還應執行專案要求的差異、格式和平台檢查。

### 12.2 證據邊界

統一入口提供儲存庫靜態驗證和本機測試證據，不證明真實 Marketplace 安裝、Hook 實際載入或 OpenClaw Gateway 執行正常。發佈或合併結論必須明確記錄哪些檢查已執行、哪些真實宿主驗證尚未完成。

# 主会话调度与恢复

**目标** 把每条片的决策交给独立上下文。一次只启动有片可做的会话，批次满载为 6。主会话留在本轮持续接收完成事件并补位。下面的 `$B` 和 `$db` 来自 SKILL.md。

## 启动前

- 确认 PowerShell 7+，检查 `Get-Command python,ffmpeg,ffprobe,node`、`Get-PSDrive -PSProvider FileSystem`。所有会话用扫描结果中的 `home`。共享根目录默认 `D:\ReelsBatch\studio`。必要时主会话先选择空间足够的 D/E 路径，各次 PowerShell 调用都设置同一 `$env:REELS_HOME`。重新指定会另建队列，续跑要用原位置。
- 主会话在共享根目录运行 `node -e "require('@napi-rs/canvas').createCanvas(1,1)"`。仅当缺依赖且要用 Canvas 时，在该目录恢复已有锁文件或一次性 `npm install --prefix $root --cache "$root\cache\npm" --no-audit --no-fund @napi-rs/canvas gsap`，TEMP/TMP 放共享根目录下 tmp。优先复用已有 `fonts`、`cache`、`node_modules`、`ffmpeg-gpu.exe`。硬件编码不可用可切换 CPU。禁用语音识别服务及本地识别模型。
- 扫描以「原片目录 + 输出目录」定位队列，以「绝对路径 + 内容摘要」识别单片。只扫描本次指定的原片目录。明确的参考样片用 `scan $inbox --exclude $sample` 跳过，多个路径重复该选项，排除项保存在本批数据库，恢复时检查 scan 返回的 excluded。用户明确要将先前的参考片纳入剪辑时，用 `--clear-excludes` 重设并重新列出仍要排除的路径。只读取用户标为参考的文件，别当待剪片。已人工验收、尚未登记的旧片才可 `python $B adopt $db $source $verifiedMp4`；仅凭文件名不能认定已完成。
- 较大批次用 `python $B status $db` 看计数和活跃任务，`status $db --all` 可经 PowerShell 过滤。不要将完整音频、未压缩帧或所有任务详情带入主会话。记下本次完成的任务 id 和输出路径，方便最后只返回新片。

## 事件循环

1. 先按下方恢复规则核对所有 active。算出本次实际可新增的数量 `k = min(6 - 活动任务数, 当前可新增的执行席位数)`，有空位才 `python $B claim $db --limit $k`。该参数是**新增数**。SQLite 事务将其限制在本队列的剩余空位。主会话一条任务只派发一次。多项目共享同一个重渲染锁。
2. 对返回的每个 `jobs[]`，保留原 `prompt`，附上本批要求、参考文件绝对路径或参考图的准确文字描述、该任务上次具体错误。勿传密钥。任务单在 `work\job.json`。主会话保存 token、项目/主机和执行者 ID 的映射。拿到 ID 立刻 `python $B bind $db $token $owner`。
3. 按下述模式合并等待全部活动任务。任何一个先结束，立即检查 `status` 中相应 token。发布成功且执行者已结束时 `python $B finish $db $token --fill 6`。在客户端可用席位更少时用 `--fill 1` 补刚腾出的一个。**马上派发本条命令返回的 jobs**，不要丢弃返回值再等一轮。有多条同时完成时逐条释放并立刻派发。剩余不足六条，继续跟完最后一个。
4. 确认执行者已经结束、未发布且无法继续时 `python $B finish $db $token --error '具体原因及修复线索' --fill 1`，同样立刻处理返回的 jobs。原片改动时先重扫。失败片排到未尝试片之后，自动补试一次，仍失败进入 failed。先解决依赖或输入缺失等共性故障，避免批量重复失败。修复后再用原扫描命令加 `--retry-failed` 重开，无需重跑 done。
5. 若还有 pending 且有可用席位，再 claim。所有活动项结清后按原参数重扫并检查 `counts`、成片和失败原因。有新任务继续循环。中途结束或用户稍后说「继续」时走恢复。此 Skill 只在被调用时运行，无后台目录监听。

### 独立会话模式

用户已明确要求新开独立会话时使用。先发现 Codex app 的 `list_projects`、`create_thread`、`wait_threads` 和 `list_threads` 工具。选择包含用户原片目录的本地项目，找不到可用项目时用本地独立任务并传绝对路径。每条片一次 `create_thread`，传 `title` 如「口播 43.1 · <完整 token>」、`prompt` 和 `target`。项目目标是 `{"type":"project","projectId":"实际 ID","environment":{"type":"local"}}`，独立任务目标是 `{"type":"projectless"}`。不复制工作树，不另建调度会话。

- 用实际 threadId 作为 owner。异步创建成功后显式等待。一次 `wait_threads` 传入全部活跃会话的 `targets`，每个包含 `threadId` 和已知 `hostId`。首次不传游标，随后把各自最新返回游标放入同一个目标的 `afterCursor`。使用有界等待如 120000 毫秒。零超时只用于恢复/查状态。完成或需要处理时立即检查该项，超时更新游标继续等待。勿轮流阻塞等待六个，也别反复读取全文或播报无变化的快照。
- 记录本轮新建 ID。在要求回执的 Codex 客户端，最后按客户端约定为本轮每个成功创建的会话单独输出 `::created-thread{threadId="实际 ID"}`。不要重发旧会话回执。未获明确授权不向已有会话另发消息。

### 独立子 Agent 模式

没有明确新开侧栏会话的指令时，使用独立并行子任务。用 `collaboration.list_agents` 确认活跃数量，`collaboration.spawn_agent` 设置 `fork_turns="none"`，名称 `reel_<token>`，消息为该条完整派工文本和参考。使用返回的唯一 ID 绑定。通过完成通知、`wait_agent` 和 `list_agents` 核实终态。完成一个新派一个，保持上下文隔离。遵守当前工具实际并发限制。若因容量暂时无法创建，确认未启动后 `python $B release $db $token` 归还多预留的空位，等待下一个完成事件。不要把占位写成已在工作。

## 资源与恢复

- 默认按系统可用内存限流。至少 3072 MiB 时最多同时运行 1 个 render 和 2 个 light，2048–3071 MiB 时合计最多 2 个，1024–2047 MiB 时合计最多 1 个，低于 1024 MiB 时暂不准入新的本地媒体进程。保持独立创作席位，已运行的进程可继续。持续低内存 180 秒或等锁 2 小时返回 75。优先等已在运行的任务退出，检查共享 logs、可用内存、磁盘余量，只释放自己可再生的代理和缓存。重试同一步，持续受阻且没有可推进工作时报告未完成片目和具体原因，留好断点。不要循环创建空会话、终止无关程序或降低内存底线。
- 每次 bind 后队列会保存活动 owner 与 token。为跨会话恢复需要的额外信息（如 hostId、上一次 wait 游标、批次参考图说明）可写在数据库同级的批次记录中。恢复时先读数据库，对照实际执行状态，再决定如何补位。

## 中断与异常

- `reserved` 表示预留。创建响应丢失时，先按任务名中的完整 token 和任务状态核查。已创建的先 bind。确认从未派发才 release 重新认领。无法确定时保留原位，处理其他任务。禁止靠超时猜测执行者已死。
- `running` 表示已绑定。按 owner 重新加入合并等待。审批或用户输入等待只在对应会话处理，其他席位继续滚动。内存超时 75 先等资源释放，在同一执行者中重试，不能重复开会话。
- `published` 表示成片已通过验证并已落盘，仍占用名额。核对发布文件和执行者终态再 finish。若发布后外部文件被改动，核实异常后用带 --error 的 finish。终态 done 才算完成。过期 token 不能发布或再次释放。若 finish 的响应丢失，先看 active 新预留项，避免重复派发。
- 低空间时优先清理当前任务自己生成且可再生的缓存。只在 done 且对应输出摘要无误后清理该任务内的重复成片和无声画面。不要删除原片、正式成片、用户文件、共享依赖、原始创作素材、剪辑脚本、时间线和数据库。磁盘清理不得跨任务或按通配符递归操作。

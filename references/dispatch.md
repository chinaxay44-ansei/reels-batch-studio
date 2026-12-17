# 批次与并发

## 主会话选片

以下为 PowerShell 示例。把 `$S` 指向本技能的 scripts 目录，其他安装位置按实际改。先预览，不打开未入选的原片做听写。希伯来语示例用 `--lang he`。未知或混合语言可用 `auto`，单条听完后再定文案。

```powershell
$env:PYTHONUTF8 = '1'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$S = Join-Path $HOME '.codex/skills/reels-batch-studio/scripts'
$root = (Get-Location).Path
$plan = @('plan',$root,'--lang','he','--limit','6','--parallel','6')
$preview = python -B "$S/batch.py" @plan | ConvertFrom-Json
$preview.jobs | Format-Table source,output
```

- 按相对路径自然排序，递归包括编号子目录，跳过点目录、导出、代理、预览、已有 Reels 成片和别的批次预留的源片。检查相似名字、不同机位和自定义历史命名。必要时重复传 `--file '01/clip-01.mp4'`，总量仍受 limit 约束。文件夹不纯净时优先显式名单。明确要剩下全部才用 `--all` 代替 `--limit 6`。
- `--brief` 传用户的具体要求。用 `--cta` 固定用户给的提示语。可用 `--lanes directions.json`，键为相对路径，分隔符用 /，值为每条可选创意方向。让会话以听到的实际内容校正方向。每个会话看不到主对话时，把重要选择和参考素材绝对路径写到任务单中。
- 同机优先复用现有 Python 与 FFmpeg。共享依赖目录依次检查 `--lib`、`REELS_SHARED_LIB` 和原片目录下的 `.reels-work/lib`。例如可传 `--lib "$HOME/reels-deps"` 指定已安装的依赖。默认队列以源目录为范围，同时操作多个盘或根目录时，给它们指定同一个 `--gate-root`。
- 检查磁盘、内存、字体、FFmpeg 和 Python。使用 Pillow 带 RAQM、numpy、scipy、soundfile、opencv-python-headless，可选 GPU 需要 moderngl、glfw。缺库时主会话仅在共享位置补一次，先预留临时盘空间。子会话不要各自安装。无需识别模型或 API 密钥。

```powershell
$batch = python -B "$S/batch.py" @plan --commit 'batch-02' | ConvertFrom-Json
$M = $batch.manifest
if ($batch.total -eq 0) { return }
python -B "$S/batch.py" status "$M" | ConvertFrom-Json
$wave = python -B "$S/batch.py" take "$M" | ConvertFrom-Json
$wave.launch
```

批次名每轮唯一。断线后沿用同名恢复清单，可直接用已有 batch.json。没有待办时不建空批次。已有其他在办批次先核实其范围，避免把同一个请求当新批次再次提交。`take` 原子预占当前空位并返回 launch 条目，调用一次就记录结果，不要试探性多领。

## 会话与滚动

明确要求独立桌面会话时，通过当前可用的 Codex 项目工具获取与根目录对应的本机项目 ID。用 `create_thread` 给每个 launch 条目独立建一个会话，传该条的 prompt，title 取原片名称。当前预设为 `model="gpt-6.3-astra"` 和 `thinking="high"`，本机项目使用 `target={type:"project",projectId,environment:{type:"local"}}`。遵守当前用户指定的模型和工具可用性，不能把另一个模型或串行工作说成六路高思考。创建回执里的实际 threadId 和 hostId 要保留，按下面方式登记。模型、项目、思考档位再用线程列表核实。只做单会话任务时用 local 作 ID。

```powershell
python -B "$S/batch.py" start "$job" "$threadID"
python -B "$S/batch.py" status "$M"
```

用线程等待或读取进度工具跟进，必要时看各工作目录和队列 events.jsonl。存活的进程显示 queued 时等待原进程，不重发渲染。子会话执行 publish 后为 delivered，仍占一个会话槽。确认该会话完成、抽看成片和校验记录后，主会话对该 job 执行 close，再调用 take 领取新空位。所有已锁定条目结束即停。跟踪每次创建返回的会话链接指令。

```powershell
python -B "$S/batch.py" close "$job"
python -B "$S/batch.py" take "$M"
```

崩溃或创建超时先按工作目录、标题、线程和文件核对。已创建的线程要找回原 ID。确认没有在跑且未交付时，用 `retry "$job"` 让同一条重新排队，也可以在获授权的原会话恢复。仅在取消该条或用户缩小范围后使用 `release "$job"` 取消它的预留。两者都不会删除原片。任务数量固定，失败优先修本条。

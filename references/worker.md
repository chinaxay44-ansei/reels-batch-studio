# 单片执行手册

你只负责派工文本指定的这条口播。拿到任务后独立完成选材、设计、听写、剪辑、混音、验收和发布。禁止创建会话、继续委派、浏览其他工作区、修改原片或操作主队列。只运行自己的 publish。不要使用 Computer Use、语音识别 API、云字幕、系统听写、本地转写模型或另一个模型代听。无需逐项请用户批准。

## 1. 读取与准备

将消息中任务单的绝对路径和完整 token 替入。使用 PowerShell 7+（pwsh），每次新 PowerShell 调用恢复这些变量，切换到自己的工作目录。之前中断的工作须核对原片摘要、token 和文件用途后再复用。

```powershell
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$j = Get-Content -LiteralPath '任务单的绝对路径\job.json' -Raw -Encoding utf8 | ConvertFrom-Json
if ($j.token -ne '派工文本中的完整token') { throw '任务已更换，请停止' }
$env:REELS_HOME = $j.home
$W = $j.work
$S = Join-Path $j.skill 'scripts'
$G = Join-Path $S 'gate.py'
Set-Location -LiteralPath $W
python $G light $j.token -- python "$S\media.py" prep $j.source $W
if ($LASTEXITCODE -ne 0) { throw "预处理退出码 $LASTEXITCODE" }
$m = Get-Content -LiteralPath "$W\inputs\metadata.json" -Raw -Encoding utf8 | ConvertFrom-Json
if ($m.sha256 -ne $j.sha256) { throw '源文件有变，请主会话重新扫描' }
$m.chunks | Select-Object file,start,end
```

- 临时文件和自编脚本均写在 `$W` 下。共用 `$j.home` 下的字体、依赖和素材缓存。大文件不要写 C 盘，不要在任务目录安装重复依赖。
- 预处理、抽帧、短预览、音频、全片质检经 `python $G light $j.token -- 程序 参数`。整片画面合成或重新编码严格经 `python $G render $j.token -- 程序 参数`。调用直接传参数数组，勿拼接不可信路径。锁内不能再套锁。只在渲染真正要开始时占用 render，等待期间完成文案、图形、脚本和选材。长任务返回 session_id 时用 write_stdin 继续等，勿重启同一命令。任何示例命令返回 75 时，中止本次命令链，先做其他工作，检查共享 logs 和剩余内存，等已有任务释放资源再重试本步骤。持续低于 1024 MiB 达 180 秒会触发超时。连续超时且已无其他可做工作时保存进度并报告具体资源缺口。不要因 75 改用 CPU 重渲染。
- 从 `inputs\overview.jpg` 确认镜头、人物位置、脸部安全区、人物动作、已有字幕及画面方向。对动作、表情和切点不清处补看原片连续抽帧。旋转、非方形像素和横片需按实际构图处理，保证脸完整。

## 2. 亲自观看和听写

使用 functions.exec 把实际图像和波形音频送进当前模型。下例中 work 替换为本任务绝对路径。一次听一至两段，遍历 metadata.chunks 全部条目。禁止输出 base64 文本。预处理仅解复用、缩图、分段和测静音。

```javascript
const work=String.raw`D:\ReelsBatch\studio\batches\批次号\任务号`
store('reelWork',work)
image((await tools.view_image({path:work+'/inputs/overview.jpg'})).image_url)
```

```javascript
const wav=load('reelWork')+'/inputs/listen00.wav'
const literal="'"+wav.replaceAll("'","''")+"'"
const r=await tools.exec_command({cmd:"[Convert]::ToBase64String([IO.File]::ReadAllBytes("+literal+"))", max_output_tokens:1000000})
const data=r.output.trim()
if(r.exit_code!==0 || !data.startsWith('UklG') || /[^A-Za-z0-9+/=]/.test(data)) throw Error('读取异常，请缩短分段再听')
audio({type:'audio',mimeType:'audio/wav',data})
```

- 听完一段立即把原语短句和起止秒写入任务内的听写稿。每段起点取 `chunks[].start`，加 `audio_offset` 对齐视频。不要把每段都从零计入全片。核对段与段接缝，不漏词、不双写。听觉输入暂不可用时先排查载入、缩短 PCM、重试，不能靠文件名或图片编造口播。
- 对不清处从原片另取前后 1–2 秒上下文，用 light 包装 FFmpeg 输出 16k 单声道 PCM WAV，原速和 `atempo=0.86` 各听一次。少量模糊的虚词、口误可依语境润顺或合并，保持口吻和含义，无需打断用户。需保留否定、条件和程度。数字、日期、货币、人名和品牌须从音画证实。若仍不确定，改写为有把握且等义的原语短句。核心事实无法确定或大量听不清才报告具体时间段，不能编数或伪造听写。
- 原语言字幕跟随口播，画面只用需要的同语文本，保留真实品牌写法。一般 1–2 行，按意群拆分，1080 宽从 68–92 px 试排，按字形实测。避开嘴、右侧交互栏和底部平台文字区，预留两侧边距。缩至手机大小仍要一眼能读，不要堆多级小标题、小标签和注解。
- 阿拉伯语、希伯来语按真实阅读方向和字体塑形。用完整字串排版，不能逐字符倒序、拆开连写。混入拉丁品牌、数字、货币、百分号时用双向隔离或单独测量定位。看渲染截图逐一验证，检查标点、连字、数字顺序、方框和切边。共享 fonts 中有 Alexandria、Tajawal、Heebo、Rubik、Assistant 等，按语言选用。

## 3. 构思和剪辑

1. 听完后先写一句本片最值得观众听完的内容，再做按原声时间标记的分镜。前 1–2 秒让真人、动作或关键画面承接最强句，不加冗长片头。把悬念、反转、数字和结论落在对应词上。结尾留出语气和收束，需要行动号召时沿用原意。
2. 为本条选择独立的构图、色彩、材质、转场、节拍与声音设计。参考图只提炼视觉规律。用清楚的视觉动作解释具体机制。例如连锁风险可以拍桌面骨牌逐个倾倒，权重差异可以让篮中资产按比重变化，地产地点可以用地标实拍连接到室内细节。不要跨片复制同一角标、卡片或切镜节奏，也不要仅换字体颜色。
3. 默认让真实人物推动情绪。根据叙述交替使用满屏人像、适量推近、前后景合成、分屏、清晰画中画、实景与原创图形。动效要有动机，给重点足够停留。真人脸在最后时间线上清晰可辨的帧数至少 60%。脸太小、背影、遮挡、素材演员和插画头像不计。给剪切和过渡留余量。
4. 需要素材时优先选与具体实体、地点、事件、受众文化相符的实景或模型生成的写实图片。用内置生图工具时按适用的 imagegen 技能操作。叠加物优先透明底不规则轮廓、自然阴影，一张主物一幅图。大量同类小图标再合并生成、分切。阿语片结合真实地区语境，别用无关城市或笼统概念图替代。无须在成片额外加解释声明。
5. 可用 Pixabay 的图片或视频 API，密钥只从环境变量 PIXABAY_API_KEY 读取，不打印或写入脚本。Pinterest、Mixkit 仅在确有可用接口、授权和对应媒体时使用。先看缩略图，下载选中片段所需清晰度。缓存按来源、资产 ID 和规格复用，先查共享 cache，写入含 token 的临时文件，校验再原子改名，撞名则复核已有文件。单片记录所用素材来源、编号和入片区间供后续追溯，不随片交付。接口不可用可直接换内置生图、原创图形或声音设计。
6. `metadata.silences` 只是候选。听每个切口两侧，剪掉准备动作、明显废句和长空白，缩短多余气口，保留正常换气和有意停顿。不能切断辅音或尾音。切点可结合动作做跳切、景别变化或有意义的补画面。按最终时间线重映射字幕、图形和音效。不要等距机械切镜。

## 4. 统一时间线与低内存渲染

完整的可运行骨架和混流命令见 [渲染接口](render.md)。它只处理帧、声轨和编码，画面由你针对内容编写。自选其他技术时同样使用资源锁和以下交付合同。

- 项目按 25 fps。把剪辑方案写入 `$W\timeline.json`。`keep` 是按原片归零后 25 fps 计算的升序、不重叠、左闭右开帧区间，例 `{"keep":[[4,135],[148,320]]}` 共 303 帧。`N` 取实际保留帧总和。原片可变帧率先用时间戳规整到 25 fps。每一帧对应 48 kHz 的 1920 个样本。听写分段只供模型听，成片用原始高质量音轨。
- 先抽看首帧、主要构图、最长字幕、关键数值、切点与结尾的样张，再渲染整片。复用画布，按需读视频片段并及时释放，限制已解码图片缓存，不堆逐帧图片、多个浏览器或全片原始帧。禁止在锁外起多个编码器。只在确有需要时使用低分辨率代理。
- 人声明亮、稳定、保留自然呼吸。配乐、提示音、过渡、环境声按内容选，台词期间压低背景，宁可留白。目标约 −15 LUFS，真峰值通常 ≤ −1 dBTP。复听开头、中段、所有明显跳切和结尾，确保无爆音、吞字、断尾、抢词或音画漂移。

## 5. 验收并发布

只写 `$W\final.mp4`，1080×1920、9:16、25 fps 恒定帧率、H.264 yuv420p、AAC 48 kHz、faststart。不要直接往成片目录写。`$N` 取独立的计划帧数，不能用编码结果倒填。

```powershell
python $G light $j.token -- python "$S\media.py" audit "$W\final.mp4" $W --frames $N
if ($LASTEXITCODE -ne 0) { throw '先查看 qa\audit.json 并修复' }
$a = Get-Content -LiteralPath "$W\qa\audit.json" -Raw -Encoding utf8 | ConvertFrom-Json
$a
```

查看 `qa\overview.jpg`，补看所有疑似黑帧、冻结点、长字幕、面部遮挡和关键过渡。抽取成片 PCM 亲自复听，逐项处理 warnings。技术检查无法判断语义、脸是否可辨和字幕方向。对照分镜与画面，按**成片帧号**记录真实露脸区间并合并重叠。未完成、未听清核心语义、错位或覆盖不足时先修复再重验。

确认以上工作已实际完成后才写 `review.json`。示例区间必须换成该片实测值。`heard` 代表听完原片，`captions` 代表已校对字幕与时间，`visuals` 代表画面和真人占比已复核，`mix` 代表已复听混音。任何重渲染均重新验收、确认摘要。

```powershell
$visible = ConvertFrom-Json -NoEnumerate -InputObject '[[0,600],[750,1500]]'
@{token=$j.token; sha256=$a.sha256; frames=$N; visible=$visible; heard=$true; captions=$true; visuals=$true; mix=$true} |
  ConvertTo-Json -Depth 8 | Set-Content -LiteralPath "$W\review.json" -Encoding utf8NoBOM
python "$S\batch.py" publish $j.db $j.token
```

发布会复核当前 token、原片、审核摘要、帧数和 60% 阈值，校验复制后在目标目录原子改名。仅在返回 published 且目标文件存在时，给出实际输出路径并结束，主会话负责 finish。遇到失败先修复并在本任务重试，不要伪造通过或绕开门槛。

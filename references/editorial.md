# 原生听写与创意

## 从原片取样

先在 PowerShell 把 `$J` 指向分配的 job.json。使用下面的命令。每次工具调用可能启动新的 shell，必要时重设工作目录与变量。

```powershell
$env:PYTHONUTF8 = '1'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$job = Get-Content -LiteralPath $J -Raw -Encoding UTF8 | ConvertFrom-Json
$S = $job.scripts
Set-Location -LiteralPath (Split-Path -Parent $J)
python -B "$S/gate.py" -- python "$S/listen.py"
python -B "$S/gate.py" --light -- python "$S/listen.py" --at 18.4 --seconds 3.8 --tempo 0.86
```

第一条会输出画面索引、完整原声的重叠片段与本地路径。第二条用于精听有疑问的词。用当前模型直接看 `listen/sheet-*.jpg`，按索引顺序听完每段 WAV。时间以 `listen/index.json` 的 start 为基准，片段重合部分只记一次。取样后要实际发给模型听看，单看波形或命令成功不等于听写过。

在提供 `functions.exec` 的环境，每次用以下方式读一个实际存在的 16 kHz 单声道 WAV。一次不要传整片。路径用索引里的绝对路径。输出截断就减小分段重试，不把编码当作文本打印。

```js
const wav = "替换成索引里的一段 WAV 绝对路径"
const quoted = wav.replaceAll("'", "''")
const r = await tools.exec_command({
  cmd:"[Convert]::ToBase64String([IO.File]::ReadAllBytes('" + quoted + "'))",
  max_output_tokens:1800000
})
const b = r.output.trim()
if (!b.startsWith("UklGR") || b.includes("truncated")) throw Error("检查路径或缩短片段")
audio({type:"audio",mimeType:"audio/wav",data:b})
```

同理用 `image((await tools.view_image({path:绝对路径})).image_url)` 看图。原片快速动作、切点、眼神、发际线、口型、衣服和背景近似色都要按需补取精确帧。工具无法接收音频时先尝试更短的单声道 PCM16 片段。确认无法听到才报告具体阻碍，不调用替代识别服务。

## 从语义决定镜头

- 先记原片时码、短句、强调词、数字单位、否定关系和上下文。对低置信片段用相邻句和正常速度重新听。保护语气转折，不把问题改成肯定，不编造费率、收益、身份或案例。切气口先保留词尾和下一句的首辅音，密集处缩短停顿，重要落点留下呼吸。强吸气优先局部降低原人声，不让背景乐跟着抽动。
- 每条在 progress.json 写 `topic_zh`、`style_zh`、`stage`，便于同批主会话快速发现重复创意。第一屏给观众一个具体的理由看下去。讲者负责建立信任和表达态度。演示要看得见过程与结果。画面和声音精确落在关键词。收尾把行动提示带回注意力中心，常驻提示不要断。
- 同一主题可以走不同的镜头逻辑。例如外汇风险用两种货币随同一浪潮起落，管理费用用一张按收费项目逐行露出的凭证。首次下单用前后回执比对，税务身份用跨境路线和基金注册地，交易胜率用九个收益与一笔亏损的对照。先为新内容另想一个更贴切的表达，别机械轮换这些例子。
- 素材具体到语言、市场、地域、币种、产品与动作。适合时使用内置生图能力，优先透明底不规则实物、明确光位和局部实拍感。主视觉分图生成，小物件可合成有间距的清单再切。希伯来语、数字和品牌文字尽量单独排版，检查标志和国旗。确实需要外部素材时按用户范围仅用 Pinterest、Mixkit、Pixabay 提供的可用 API，密钥读现有环境变量，不把它写进任务或脚本。缺接口时换原创图解或内置生图。
- 讲者可全屏、分屏或清楚可辨的画中画。原片形状或位置变化时重做遮罩和跟踪，重点查眉眼、耳朵、头发和肩线。遮罩不干净就改成有意设计的实拍画框。遮嘴、太小、静态头像和全遮挡时长不计入露脸。
- 保持希伯来语或阿拉伯语逻辑顺序，交给 RAQM 排版。拉丁缩写、百分号、货币、斜杠和 S&P 500 逐一看成图。避免整句手工倒序或按单字符逐字拆阿语。字体缺 ₪ 时单独换用覆盖它的字形。例如本机 Georgia Bold 缺少 ₪，Rubik Bold 可用。字号根据句长拆行，主字幕一到两行，重音只点重要词，避免同层信息打架。

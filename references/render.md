# 流式渲染接口

以下命令沿用 worker.md 的 PowerShell 变量。每条片只共用读写帧和采样时钟。相机运动、图形、素材、字幕和音乐单独设计。使用正序原声剪辑时可直接采用下列接口。

## 原声

```powershell
$tl = Get-Content -LiteralPath "$W\timeline.json" -Raw -Encoding utf8 | ConvertFrom-Json
$N = 0
foreach ($span in $tl.keep) { $N += $span[1] - $span[0] }
python $G light $j.token -- python "$S\speech.py" $W
if ($LASTEXITCODE -ne 0) { throw '音轨剪辑失败' }
```

`speech.py` 按 metadata 的音画偏移取默认原声音轨，以 48 kHz 单声道导出 `speech.wav`，每个保留区间头尾做 7 ms 淡入淡出，不改变总时长。输出 padded_tail 大于一帧时复听确认；避免保留多余无声尾部。需要完整立体声或特殊转场时自行混音，保证总长 `N × 1920` 个采样。将自制混音保存为 `mix.wav`。不需要配乐时也要调好人声电平。以复听和响度检测结果决定处理力度。

## 画面

在工作目录编写 `render.cjs` 和本片的 `design.cjs`。后者导出 `paint({canvas,i,source,t,timeline})`，可异步加载一次资源，在 canvas 自身绘制或返回另一张 1080×1920 画布。原始画布会被复用，跨帧留存需自行拷贝小图。时间和动画完全由成片帧号控制。

```javascript
const path=require('node:path'), fs=require('node:fs')
const read=f=>JSON.parse(fs.readFileSync(f,'utf8').replace(/^\uFEFF/,''))
const job=read('job.json'), tl=read('timeline.json'), meta=read('inputs/metadata.json')
const {frames,encoder}=require(path.join(job.skill,'scripts','stream.cjs'))
const {paint}=require('./design.cjs')
async function render(){
  const video=encoder('picture.mp4',process.argv.includes('--gpu'))
  try{
    for await(const f of frames(job.source,tl.keep,tl.layout,meta.video.index)){
      const output=await paint({...f,t:f.i/25,timeline:tl})
      await video.write(output||f.canvas)
    }
    await video.finish()
  }catch(error){video.abort();throw error}
}
render().catch(error=>{console.error(error);process.exitCode=1})
```

`frames` 先按实际时间戳统一为 25 fps，依照 keep 取帧。`i` 是成片帧，`source` 是规整后的原片帧。默认按方形像素居中满幅裁切。人物偏侧、横屏多人或非方形像素先试拍样张，必要时将 `tl.layout` 设为输出恰好 1080×1920 的 FFmpeg 滤镜字符串，或自行重构图。可注册 `job.home/fonts` 中适用的字体。Canvas 由工作目录的上级共享依赖提供。不要在渲染循环内联网、读入全片、每帧启 FFmpeg 或重新加载大图。

```powershell
python $G render $j.token -- node "$W\render.cjs" --gpu
if ($LASTEXITCODE -ne 0) { throw '检查渲染日志；仅在硬件编码故障时移除 --gpu 重试' }
python $G light $j.token -- ffmpeg -nostdin -y -v error -threads 2 -i "$W\picture.mp4" -i "$W\mix.wav" -map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 192k -ar 48000 -movflags +faststart "$W\final.mp4"
if ($LASTEXITCODE -ne 0) { throw '混流失败' }
```

按 worker.md 的 audit 与 review 完成验收。勿用强制截短掩盖错位。若设计必须重排叙事、变速、并画或使用特殊色彩转换，可自行实现音画管线，仍需同一帧时钟、资源锁与独立核算的计划帧数。

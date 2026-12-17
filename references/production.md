# 制作与交付

## 工作区与时钟

脚本在 job.json 所在目录运行，`$S` 从任务单的 scripts 字段取得。`python -B "$S/gate.py" -- python -u render.py` 会把共享依赖和工具目录放入 PYTHONPATH，临时文件写入本条 tmp。不要在已持锁的程序里再次申请锁。轻量导入、精听与单帧测试可用 `--light --`。长解码、整段音频合成、预览编码、正式渲染、逐帧扫描走同一队列，尽量分开提交各阶段，让其他会话有机会进入。锁只用于计算，等模型回复或做分镜时不要占锁。

`listen/probe.json` 保存原始流信息。核对起始 PTS、旋转、色彩空间、分辨率、帧率、音轨长度。有 1082 宽、1934 高和 44.1 kHz 的实际来片，不能按上一条的尺寸读管道。工具使用 25 fps 工作时钟和 48 kHz，每帧 1920 个音频采样。非 25 fps 源片把时间映射到 25 fps 工作帧后，在 cut.json 写 `edit_rate: 25`。可变帧率、动态范围或起点不一致时按真实 PTS 先处理。音频短一点可在确认结束后补静音，不要丢最后一个字。

```python
from editkit import Edit, write_mix
e = Edit.from_gaps(total, gaps, tail=0)
cues = e.cues(source_lines)
voice = e.voice(fade_ms=7, soften=soften)
write_mix("mix.wav", mix)
e.encode(job["source"], "mix.wav", draw, dest="master.mp4", lang="heb")
```

上面是接口关系。total 是工作时钟总帧，gaps 是经复听确认的原片秒数区间，source_lines 是原片起始秒数与字幕文本对，soften 是成片上要压低的非语音区间 `(起秒,止秒,降低dB)`。显式保留帧时用 `Edit([[a,b],...],tail=0)`，左闭右开。用 `e.time(原片秒)` 映射一次，`e.frames[n]` 反查。尾帧如延长，应安排独立动作与声音收束，不要定格张嘴的讲者。

## 可选合成工具

按内容设计本条的 `draw(n,src_index,rgb)` 和原声混音 mix。回调接收成片帧号、源工作帧号和只读 RGB 数组，返回 1920×1080×3 的 uint8 数组、同尺寸 RGB PIL 图或 RGB 字节。只保留当前帧。若自行实现渲染，同样导出 1080×1920、方形像素、25 fps、H.264 High 4.1、yuv420p、Rec.709、faststart 和 AAC 48 kHz。首版可先用若干单帧检查排版和景深。

- `layers.Stage()` 提供隐藏 OpenGL 画布。每帧 `s.begin(n)`，用 `s.live(rgb)` 重写纹理，`s.cover(tex)` 满幅或 `s.draw(tex,x,y,w=...,r=...,ry=...,rx=...)` 透视摆放。`s.get(key,make_image)` 缓存图片，`s.discard(key)` 释放过场素材。可用 shade、crop、curl、wipe、sh 控制投影、裁切、纸弯曲、擦镜和扫光。单帧切换、镜头运动、材质和特效由你设计。调色完成执行 `s.post()`，再画主字幕和最后一层常驻提示，返回 `s.finish()`。最终在 finally 中 `s.dispose()`。没有 OpenGL 时可直接通过 Pillow 或 OpenCV 生成 RGB。
- `lettering.line(text,font_path,size,direction="rtl",max_width=880)` 返回透明位图，缺字会报出字符。用 `lettering.ltr("PDF")` 包裹混合文字里的拉丁片段。时间表保存普通文本。提示语始终有足够反差，最后合成，不受模糊、遮罩、推拉或淡出影响。1080 宽时提示条可从 x=70–940、y=1400–1540 试排，再按构图微调。
- `soundkit` 提供 note、hit、snap、hat、noise、fil、peakfilter、room 和 limit。可用 `bed=np.zeros((e.N*1920,2),np.float32)`、`put(bed,t,note(60,.6),-29)` 构建专属节拍，再混入 `voice[:,None]`。原声优先，可针对实际底噪做低切、去齿音与轻压缩。试听剪口、强音和结尾。编码后可从约 −15 LUFS、真峰值不高于 −1 dBTP 起调，按实际内容决定。单独保留对白和音效便于微调。

## 验收

在工作目录保存带时间的字幕表和 `cut.json`。下例只展示字段关系，文件路径和秒数换成本条数据。

```json
{
  "source": "D:/项目/原片.mp4",
  "output": "master.mp4",
  "topic_zh": "转仓前核查",
  "style_zh": "两个账户之间动态转移证券",
  "transcript": "cues.json",
  "keep_src_frames": [[5,95],[104,194]],
  "edit_rate": 25,
  "face_intervals": [[0,1.9],[4.6,6.8]],
  "cta": "שלחו לי PDF בפרטי וקבלו את הקובץ",
  "cta_box": [70,1430,942,1530],
  "ref_sec": 0.52,
  "patch_sec": 0.72,
  "patch_box": [318,408,772,814],
  "checks_s": [0.56,1.44,2.5,3.83,5.42,6.93],
  "notes": "记录影响听感或含义的重要处理"
}
```

- output 是该目录内的待检 MP4，source 与任务单一致。face_intervals 是成片上真人可见的秒数区间，重叠只计一次。cta_box 框住稳定的整句提示，patch_box 可选，取 patch_sec 上眼睛和鼻梁的真实细节。两个框均为原输出像素 `[左,上,右,下]`。checks_s 放全部字幕中点及过场附近的时间。程序会补首尾。
- 核对字幕表连续、开头与结尾、数字和句意。首帧或参考帧先目测确实是整句，逐帧比对三段字形只能发现缺失、遮盖和大幅移动，不能判断字义。脸部小块匹配只做同一镜头复核，不是人脸检测。更换画幅、方向、人像遮挡或多机位时，用实际帧核准并更新区间。看 qa 里的接触表，按时间回看可疑帧，复听压缩后的最终音轨。
- `check_export.py` 验证画幅、色彩、容器、逐帧解码、亮度、提示、时长、保留片段人声互相关和响度。review 中有问题先修正并重查。仅确认属于合理变化时才在 publish 加 `--review-note` 记录实际复查。已按有限范围 BT.709 转码的 H.264 仅缺标签时，可用 `tag709.py master.mp4 tagged.mp4` 无损重封并验证数据一致，改 cut.json 指向新文件再验收。不可借此代替真正的色彩转换。
- 交付前确定本条所有会话内检查完成，按下列命令执行。publish 只落到本地指定路径，文件摘要和源片不一致时先排查。已交付文件复核时用 done.json 和另一个 `--out` 目录，避免覆盖原始验收记录。

```powershell
python -B "$S/gate.py" -- python "$S/check_export.py" cut.json --strict
python -B "$S/batch.py" publish job.json
```

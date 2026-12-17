# Reels Batch Studio

把一个文件夹里的真人口播分给独立的 Codex 会话，按每条内容分别设计竖屏短视频。可以指定总共做几条、同时开几个会话。多个会话共享依赖，长时间渲染按顺序执行。

在 Codex 中进入原片目录，试着说

> 用 $reels-batch-studio，只剪接下来的 6 条。开 6 个独立会话，用 GPT-6.3 Astra 高思考。保留原声，按每条内容分别设计画面和字幕，完成这 6 条就停。

## 安装

以下命令适用于 Windows PowerShell 和已登录的 GitHub CLI。首次安装时运行，目标目录应为空或尚未创建。示例使用默认的 Codex 技能目录。

```powershell
$skill = Join-Path $HOME '.codex/skills/reels-batch-studio'
gh repo clone chinaxay44-ansei/reels-batch-studio "$skill"
python -m pip install -r "$skill/requirements.txt"
ffmpeg -version
ffprobe -version
python -c "from PIL import features; print('RAQM', features.check('raqm'))"
```

建议使用 Python 3.12 或更新版本。FFmpeg 和 ffprobe 需要能从命令行调用。希伯来语和阿拉伯语需要支持对应字形的字体，以及启用 RAQM 的 Pillow。需要 OpenGL 合成时再安装 `moderngl` 和 `glfw`。

剪辑会话需要能直接读取图像并听取音频。模型负责听写、构思分镜和审片。脚本负责抽帧、分段、排队、合成和验收。独立会话的创建和模型选择取决于当前 Codex 客户端及账号可用能力。

## 先预览，不生成成片

在原片目录运行以下命令。只列出拟选的源文件和输出路径，不会创建任务或启动会话。

```powershell
$S = Join-Path $HOME '.codex/skills/reels-batch-studio/scripts'
$preview = python -B "$S/batch.py" plan . --limit 6 --parallel 2 --lang he | ConvertFrom-Json
$preview.jobs | Format-Table source,output
```

- `--limit 6` 固定本批总量。`--parallel 2` 同时最多处理两条，完成一条再补一条。默认总量和并发数均为 6。
- `--lang he` 选用希伯来语提示。阿拉伯语使用 `ar`，未知语言使用 `auto`。可用 `--cta` 指定整句常驻提示。
- `--commit batch-02` 写入任务清单。批次名可用英文字母、数字、连字符和下划线，以字母或数字开头。用同一批次名可恢复清单。详见[批次与并发](references/dispatch.md)。
- 交付原语言 1080 × 1920 MP4。清晰的动态真人画面累计至少占 30%。逐帧检查常驻提示，并复查声音、口型和字幕。工作文件留在原片目录的 `.reels-work` 下。

## 使用说明

[Skill 入口](SKILL.md) · [原声听写与创意](references/editorial.md) · [渲染与验收](references/production.md)

**旧批次续跑**　如果已有 `jobs.sqlite` 或正在用 `scan`、`claim`、`finish`，请继续使用[旧版代码和说明](https://github.com/chinaxay44-ansei/reels-batch-studio/tree/070a018421fecdb633bd041a69e8903e8f7b5592)。新版以 `batch.json` 管理批次，不会读取旧版数据库。旧批次完成后再切换，以免重复选片。

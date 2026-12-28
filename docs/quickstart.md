# 本地试跑：从输入到检查报告

先看 [环境与依赖](../skills/live2d-from-art/references/setup.md)。本页以 **Windows PowerShell** 为例，在独立的项目目录里运行，不用管理员权限。请将三个路径替换成自己电脑上的真实位置，优先复用现有的项目环境。

```powershell
$tools = "$HOME/.agents/skills/live2d-from-art/scripts"
$python = ".\.venv\Scripts\python.exe"
$core = "C:/your-sdk/Core/live2dcubismcore.min.js"  # 仅在验证时用，须可信且能在 Node 加载
```

如果你克隆了整个仓库，把 `$tools` 指向仓库内的 `skills/live2d-from-art/scripts`。桌面客户端也可能使用 `$HOME/.codex/skills`。以下各次 `--out` 都要指向新目录；不要覆盖立绘或已有模型。

## 1. 你的图是哪一种？

**只有一张平图**

```powershell
& $python -B -X utf8 "$tools/run.py" .\portrait.png --out .\pass01
```

打开 `pass01/01_input/contact_sheet.png` 和 `source.png`。多视图用 [裁框参数](../skills/live2d-from-art/references/intake.md) 选清晰的正面，不要将四个人当成一个人去绑定。输出 `needs_outlines` 时，把裁后的 `source.png` 交给能看图的执行者，按 [轮廓格式](../skills/live2d-from-art/references/cut.md) 生成 `cut.json`。有需要时可以用安装包中的 `assets/trace.html` 离线修点。

```powershell
& $python -B -X utf8 "$tools/run.py" .\pass01\01_input\source.png --plan .\cut.json --trial --out .\pass02
```

重点检查 `pass02/02_cut/ownership.png` 和深浅底叠图。试移后露出的脸、发根和眼白需要补画；边缘延伸不等于完成补绘。把修好的同画布分件放进 `layers/` 后继续。

**已经有同画布的透明 PNG 分件**

文件名按从底到顶的顺序编号，比如 `001_body.png`、`002_face.png`、`003_front_hair.png`。只放一套中性态，不要混入合成图或多套服装。分层 PSD 可以直接作为输入，但先确认 [图层与混合模式](../skills/live2d-from-art/references/intake.md)。

```powershell
& $python -B -X utf8 "$tools/run.py" .\layers --trial --out .\pass03
```

## 2. 让真实模型转头

上面两条 `--trial` 命令没有传 Core，会得到 `trial_without_core`。需要确认加载和实际渲染时，加 `--core`，换一个新目录。下面用已经准备好的 `layers/` 举例；平图也可以使用第 1 步的 `source.png` 和 `--plan`。

```powershell
& $python -B -X utf8 "$tools/run.py" .\layers --trial --core $core --out .\pass04
```

- `Trial/Trial.model3.json` 是运行入口。整个 `Trial/` 都要保留。
- `review/nine.png` 是固定机位静态九向；`review/probe.json` 是实际加载和几何数据。没有图形环境时可以加 `--no-grid`，但要注明未渲染。
- 若 `stage.json` 的部位显示 `not_tested`，先读报告中的真实网格 ID，再按 [专项测量说明](../skills/live2d-from-art/references/probe.md) 建立 `map.json`，以 `--map .\map.json` 在新目录复测。没有独立分件就不能宣称测过该部位。
- 大幅歪头叠加身体侧倾时若发生画框裁切，用 `--padding` 扩画布；不要单独挤压耳尖。像素量要按这张画重新定，测量区域也要同步平移。

## 3. 试动作与配置建议

仅对本工具生成、尚无动作的试绑副本运行：

```powershell
& $python -B -X utf8 "$tools/practice.py" .\pass04\Trial --probe .\pass04\review\probe.json --out .\audition01
& $python -B -X utf8 "$tools/vts_plan.py" .\audition01 --out .\audition01-plan
& $python -B -X utf8 "$tools/check_package.py" .\audition01 --report .\audition01-check.json
```

根据实际模型可用参数，最多生成九向、侧倾、头身反向、左右眨眼、模拟开口五段非循环动作。不要设置成循环待机。中文面捕计划用于手动对照，并非实际拍摄或声音识别。结构检查不替代 Core 加载，更不替代真机校准。

## 4. 核验下载包

直接下载 ZIP 时，可在 PowerShell 中运行 `Get-FileHash .\live2d-from-art.zip -Algorithm SHA256`，与**同一版本**的 `SHA256SUMS` 比较。克隆仓库后可从仓库根目录运行 `python -B tools/verify_release.py`，确认 ZIP 与随包源码逐文件一致，不依赖 SDK。

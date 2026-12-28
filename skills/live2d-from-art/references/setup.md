# 环境与产物

工具默认离线。Python 3.10+；已在 3.12 测试。先检查工作区是否已有环境。不需要安装 Cubism Editor 来跑基础导出。建议按需建项目私有虚拟环境，不往用户全局安装包。

- 入图及结构检查：Pillow 10.1+。分层 PSD 另装 psd-tools（测试版 1.28）。
- 平图粗拆需要 NumPy、SciPy；PNG 基础导出需要 NumPy 和 Pillow。随包 `scripts/vendor/autorig/` 含 `live2d-autorig-claude` 的必要 Python 模块（henceketh，MIT），保留原许可证；不带人设、模型、原图、编译工具链、SDK、权重或本机路径。免下载单独的导出器。使用其他版本时 `--exporter` 只指定自备、可信、接口兼容的源码。
- 网格验证需要 Node 18+ 和自备的、可在 Node 下运行并内嵌 Wasm 的官方 Cubism Core for Web JS（实测 5.1.0）。从 Live2D 官网取得符合许可的 SDK，不接受第三方模型包附带的 JS。渲染需 ModernGL 5.x 和 OpenGL 3.3。物理连续回放另需可用的 Cubism Framework 或目标应用。未提供这些工具时不要虚构结果。
- 面捕需要目标设备和 VTube Studio，实机操作、插件授权、录音由用户决定。无麦克风时保留摄像头嘴型、手动示范，不能称为分音识别。安装 Skill 不会自动装环境，也不会启动设备。

可选依赖安装命令（在用户同意的环境中按需选择，联网前确认）：

```sh
python -m pip install "Pillow>=10.1" numpy scipy
python -m pip install psd-tools "moderngl>=5.8,<6"
```

## 入口与状态

将 `scripts` 换成脚本的完整路径，从一个独立项目目录运行。`run.py` 组合了分步工具，不代替视觉判断。单图第一轮收到 `needs_outlines` 后，代理应读图继续输出 `cut.json`。已有层先审查；`layers_for_review` 是待复核。`trial_without_core` 是尚未加载的试绑；`trial_for_review` 表示已加载，**不表示通过或已交付**。`incomplete` 先看 failed_at。输出目录已存在时换新版本。不要在模型目录里堆检查图。

```sh
python scripts/run.py character.png --out v01
python scripts/run.py character.png --plan cut.json --out v02 --trial
python scripts/run.py layers --out v03 --trial --core core.cjs
python scripts/run.py layers --out v04 --trial --core core.cjs --map map.json
```

- `--crop` 用原图像素；计划的 `size` 和轮廓坐标必须以裁完的 `source.png` 为准。用已裁好的 source.png 重跑时不要额外重复裁框。
- `Trial/` 只装运行试样。`review/` 装结构报告、面捕计划、可选 Core 报告和静态九格，`--no-grid` 可在无图形环境下跳过渲染。`stage.json` 保留阶段和未验证项。没有网格映射时输出各部位未测试是正确行为；用 `review/probe.json` 的 ID 继续专项检查。
- Skill 层数由图决定。脚本不包含画图模型，平图要由能看图的执行者编写轮廓和补画。工作软件或素材不足时，最有用的交付是中间分件、可复测的模型与明确待办。

若头发、耳朵、手臂靠近画幅边缘，在 `--trial` 时按需使用 `--padding 64`。在新目录回归测试边缘，ROI 一并修正（详见 stable.md）。

# 固定机位九向 PNG

在项目目录运行，将示例里的 `scripts/` 替换为本 Skill 的实际脚本路径。保留 `scripts/render_grid.py` 与同目录的 `grid_core.cjs`。需要 Python 3.10+、Pillow 10.1+、NumPy、ModernGL 5.x、可创建 OpenGL 3.3 独立上下文的显卡驱动，以及 PATH 中的 Node.js 18+；不用 npm 包。

```sh
python -m pip install "Pillow>=10.1" numpy "moderngl>=5.8,<6"
python scripts/render_grid.py MODEL_DIR --core TRUSTED_CORE_JS --out NEW_IMAGE.png
python scripts/render_grid.py MODEL_DIR --core TRUSTED_CORE_JS --crop 128,64,1152,1088 --size 512 --out face.png
```

- `--core` **会执行该文件**。请自行准备可信、支持 Node、内嵌 Wasm、带一致性检查和颜色接口的 Cubism Core JS（实测 5.1.0）。必须放在模型包外，不使用模型附带的脚本。本工具不附带 Core，不联网。模型只读，顶层须有唯一 `.model3.json`；只取包内 `.moc3` 和静态 PNG 图集，不跟随链接或越界引用。输出父目录须存在，PNG 须在包外且不存在。
- **同一机位**：默认全画布。`--crop 左,上,右,下` 使用 Core 画布像素，原点左上，右下界不含；允许留白，例如 `--crop=-50,0,950,1000`。九格不单独平移、缩放或追脸。`--size` 为单格长边（默认 640，128～2048），`--ssaa 1|2|3` 为超采样（默认 2，乘积 ≤ 4096）。`--bg EDF1F5` 设底色；`--plain` 去标签和边距，输出 RGB 拼图。
- **九向定义**：从左到右为 X 最小、默认、最大；从上到下为 Y 最大、默认、最小。默认轴 `ParamAngleX`、`ParamAngleY` 可用 `--x-id`、`--y-id` 改名。`--amount 0.6` 取默认到两端距离的 60%。缺轴或默认值不在两端之间时拒绝。其他参数每格重置为默认，可重复 `--set 参数ID=值` 固定已有非 XY 参数，例如 `--set ParamEyeLOpen=0 --set ParamEyeROpen=0.5`。轴正负的视觉意义以实际绑定为准。
- **按真实网格静态渲染**：逐格读取 Core 变形顶点、可见性、绘制顺序、透明度、乘色和滤色；按 UV、纹理编号及单双面绘制，支持普通、加算、乘算、同级多源蒙版及反相。蒙版取源贴图 Alpha，不用源网格在彩色通道的显示透明度替代。若虹膜消失，先查眼白蒙版有无透明空洞；脚本不会自动补画或跳过遮罩。
- **限制**：仅支持小端 MOC3 版本字节 1～5，拒绝嵌套蒙版、扩展混合、离屏分组等不支持的结构。上限为 256 MiB MOC、64 张图集（单边 ≤ 8192、合计 ≤ 128 Mi 像素），还受显存和 Core 版本限制。无物理、动作、表情文件、Pose 或 VTS 输入，不模拟应用内镜头与后处理。九格用于横向对照，不能代替连续运动验收。

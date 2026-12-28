# 透明分层 → 基础 Live2D 运行包

从项目目录运行，下例把 `scripts/` 换成 Skill 内脚本路径。默认使用随包 MIT 导出模块，推荐启用[稳定试绑](stable.md)。`--out` 必须是**尚不存在**的新目录，不能放在输入或导出器内。

```sh
python -X utf8 scripts/build_base.py work/layers --out Base --stable-rig
```

- **依赖**：本机实测 Python 3.12、NumPy、Pillow。可选 `--exporter` 指你信任的兼容仓库根目录（含 `src/autorig/`、`src/moc3/`），不是 `src/`。本地导入其分类、解析形变、`RigBuilder`、物理和清单模块，不下载或修改仓库。依赖该版私有函数 `_make_context`、`_plan_deformation`，换版需复测。走 PNG 网格路径，不需要 PSD、`psd-tools`、`triangle` 或 `scikit-image`。
- **输入**：只读顶层静态 PNG，原画布尺寸与偏移一致，每层都要有可见和全透明像素。按文件名忽略大小写、字典序从底到顶，建议补零：`01_back_hair.png`、`02_body.png`、`03_脸.png`、`04_eye_L.png`、`05_eye_R.png`、`06_嘴巴.png`、`07_刘海.png`。可细分 `eye_white_L`、`iris_L`、`eyelash_L`、`brow_L`，右侧同理。L/R 对应参数后缀；检查终端的分类和侧别，推测错时重命名再导出。不要混入合成预览、背景、互斥表情或备份。
- **输出**：以 `.model3.json` 为入口，连同 `.moc3`、`.cdi3.json`、独立分区的 PNG 图集和有适配部件时的 `.physics3.json` 整目录交接。`--name Base` 指定文件名前缀；`--no-physics` 关闭摆动；`--atlas-size 2048` 固定图集边长（默认自动选 512～4096，可多页；单层超出可用区会缩小纹理，不改画布）。
- **边界**：单图拒绝；少层只能试绑，缺失的五官不会生成对应控制。每层一个矩形网格；同侧且唯一相邻的独立眼白可以裁剪虹膜和眼内高光，因此要把眼白补满。不会复原任意剪贴、遮挡补画或复杂表情。导出不是 Core 验证，也不是可编辑 `.cmo3`、VTS 配置或成品。仅本地生成，不上传、不覆盖。

- `--padding N` 每侧增加 N 个原图像素的透明留白，不改变源贴图；ROI 对应地加 N。`--stable-rig` 启用身体携头、肩颈不追头的分支，`run.py` 调用时默认开启。

## 从一张立绘开始做自己的 Live2D

请在下方 **Assets** 下载 **`live2d-from-art.zip`**，不是 `Source code`。这是中文 Codex Skill，不是可直接导入 VTube Studio 的角色包。

### 安装

1. 解压后查看 `live2d-from-art` 文件夹，打开应直接看到 `SKILL.md`。
2. 确认信任源码后，把整个文件夹放入 Codex 用户技能目录（一般是 `~/.agents/skills/`，使用 `~/.codex/skills/` 的客户端按实际路径安装）。只放一份。
3. 新开对话，附上自己的立绘或分件，粘贴：

```text
$live2d-from-art 请按我上传的立绘制作 VTube Studio 形象。保留原画风，先给我拆件和补画清单，再做基础试绑、九向与头身反向测试，展示实际模型回放和未通过项。
```

### 包含什么？

离线描点、分层试切、原生运行模型基础导出、真实网格测量、九向渲染、非循环试动作和中文面捕建议。安装技能不等于安装依赖。脚本需要 Python，实际加载与渲染还需要自行准备可信的 Cubism Core、Node.js 和图形环境。

[中文快速入门](https://github.com/xiaoyehh233/live2d-from-art/blob/v1.0.0/docs/quickstart.md) · [环境与依赖](https://github.com/xiaoyehh233/live2d-from-art/blob/v1.0.0/skills/live2d-from-art/references/setup.md)

单图仍需逐角色补绘和精修。发行包不含玫铃模型、原始分件、个人配置或专有 SDK。随附 `SHA256SUMS` 用于校验下载文件。

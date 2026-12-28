![从立绘到 Live2D：玫铃 V9 工作法](docs/images/cover.jpg)

# 立绘到 Live2D · 玫铃工作法

**[下载 Skill 安装包（ZIP，169 KB）](https://github.com/xiaoyehh233/live2d-from-art/releases/latest/download/live2d-from-art.zip)**　·　[备用下载](https://github.com/xiaoyehh233/live2d-from-art/raw/refs/heads/main/dist/live2d-from-art.zip)　·　[发行版本](https://github.com/xiaoyehh233/live2d-from-art/releases)　·　[使用手册](skills/live2d-from-art/SKILL.md)　·　[更新记录](CHANGELOG.md)

`live2d-from-art` 是给 Codex 用的中文 Skill。把立绘交给它，从拆件、补画清单和基础绑定开始，用实际模型检查转头、眨眼和头身分控，再为 VTube Studio 准备面捕参数。

**下载的是制作工具，不是玫铃模型。** 只有一张正面图也能开始，但看不见的侧脸、闭眼线和衣服背面仍要补画。下方分别展示单图试绑与多轮精修的区别。

## 第一次用：安装、发图、看结果

1. 下载上方 ZIP 并解压。打开 `live2d-from-art` 文件夹，应直接看到 `SKILL.md`、`agents`、`assets`、`references`、`scripts`。安装前可以先[查看源码](skills/live2d-from-art)。
2. 把这个文件夹放到 Codex 读取的用户技能目录。常用位置是 `~/.agents/skills/`，Windows 可在文件资源管理器中输入 `%USERPROFILE%\.agents\skills`。若客户端使用 `~/.codex/skills/`，按实际配置选一处即可。不要多套一层，也不需要把它放进 VTS 的模型目录。
3. 新开对话，附上有权使用的 PNG、JPG、四视图、分层 PSD 或透明 PNG 分件。粘贴下面这段。若未识别技能，检查目录层级后重启客户端。

```text
$live2d-from-art 请把我上传的立绘做成 VTube Studio 模型，保留原画风。
先检查环境、识别正面，标出遮挡与补画位置。请你完成第一版轮廓和拆件。
用固定机位跑九向，再分别测头转身不动、身体侧倾和头身反向。
检查半闭眼、闭口、发梢急停和回正，没通过的地方给我看局部对照。
继续精修，最后交运行包、中文面捕建议和实模回放，标明未实测项。
```

<details>
<summary>也可以让 Codex 从 GitHub 安装指定版本</summary>

如果环境提供 <code>$skill-installer</code>，在对话中发送：

```text
$skill-installer 请从 https://github.com/xiaoyehh233/live2d-from-art/tree/v1.0.0/skills/live2d-from-art 安装这个 Skill。若已存在同名技能，请先告诉我，不要覆盖。
```

安装技能不会自动安装 Python 依赖、Cubism Core 或 VTube Studio。详见 [Codex Skills](https://developers.openai.com/codex/skills/) 和[环境清单](skills/live2d-from-art/references/setup.md)。

</details>

## 一张立绘能做到哪一步？

这次用 C04 四视图的正面裁图试跑：外轮廓参考已有透明版，内部重新描出 **21 个分件**。第一次把虹膜从眼白里抠走，图层叠回去看不出问题，模型一动虹膜却消失了。把眼白补成完整底层后，虹膜才有了可移动的遮罩。

![从正面裁图、21 层试切，到 Cubism Core 渲染的九向](docs/images/trial.jpg)

本例导出了 21 个网格、22 个参数和 8 组物理，使用 Cubism Core 加载并采样了 135 个静态姿态。刘海边线和肩部遮挡还需修整。**这些数字是一次测试结果，不是每张图的固定配置。**

| 阶段 | 工具能交什么 | 要看哪一处 |
| --- | --- | --- |
| [读图](skills/live2d-from-art/references/intake.md) → [拆件](skills/live2d-from-art/references/cut.md) | 原图、坐标、分区图、透明图层 | 移开刘海后脸底有没有洞？隐藏虹膜后眼白是否完整？ |
| [基础试绑](skills/live2d-from-art/references/export.md) | `.model3.json`、`.moc3`、图集及适用的物理文件 | 中性态能否叠回原画？衣领是否错误地跟着头走？ |
| [网格测量](skills/live2d-from-art/references/probe.md) → [固定机位九向](skills/live2d-from-art/references/grid.md) | 真实模型的顶点变化和九格图 | 身体居中时肩颈不漂，身体侧倾时肩颈要动。没有标注的部位算未测。 |
| [试动作](skills/live2d-from-art/references/practice.md) → [面捕](skills/live2d-from-art/references/vts.md) | 可用参数对应的非循环动作、中文映射建议与冲突检查 | 慢眨、撇嘴和急停是否自然？动作结束后是否释放面捕？ |
| [精修](skills/live2d-from-art/references/production.md) → [交付](skills/live2d-from-art/references/package.md) | 逐项修正、引用检查和最小运行包 | 解压到空目录重测，别只发一个 `.moc3`。 |

## 玫铃 V9：怎样判断绑定改好了？

固定身体，观察同一次抬头。左侧旧版连衣领也被提起来，右侧把衣领和耳根的运动分开。再做一次相反的测试：固定头部参数、让身体侧倾，确认没有把整个人冻住。

![V8 与 V9 同一输入的实际模型回放：注意衣领和远侧耳朵](docs/images/motion.gif)

[放大看肩颈与耳廓的测量结果](docs/images/collar.jpg) · [查看真实网格和九向转头](docs/images/angles.jpg) · [验收清单](skills/live2d-from-art/references/acceptance.md)

这一段是**精修工程的参数回放**，不是单图脚本的默认输出，也不是摄像头实录。V9 用过多视图与其他服装原画。模型能加载、转动时不穿帮和摄像头跟得准，需要分别测试。

## 运行条件和常见问题

- **只想先试一下？** 入图用 Python 3.10+ 和 Pillow。单图试切另需 NumPy、SciPy；PSD 另需 `psd-tools`。基础导出器已随包提供。[按需安装依赖](skills/live2d-from-art/references/setup.md)
- **为什么第一步停在 `needs_outlines`？** 平图没有真实图层。让执行者根据 `source.png` 描出轮廓并补画，或在解压后双击 `assets/trace.html` 离线校对 `cut.json`。图层已经齐全就不用重切。
- **没有九向图？** 真实加载需要 Node.js 和自行取得的 [Cubism Core for Web](https://www.live2d.com/en/sdk/download/web/)，渲染还需 ModernGL 和 OpenGL 3.3。没有 Core 可以先导出未验证试样，不要把它算作通过。
- **能直接导进 VTS 吗？** `Trial/` 是基础试绑。`review/vts/` 里的中文配置单不是 `.vtube.json`，要在目标设备按实际范围校准。也不会生成可编辑的 `.cmo3` 工程。

[开发者快速试跑](docs/quickstart.md) · [检查安装包 SHA-256](dist/SHA256SUMS) · [报告问题](https://github.com/xiaoyehh233/live2d-from-art/issues)

## 素材与第三方组件

制作思路参考 [Live2D-AutoRig](https://github.com/InariNGT-Ofiicial/Live2D-AutoRig) 和 [EasyVtuberLive2D](https://github.com/yuyuyzl/EasyVtuberLive2D)。导出模块来自 `live2d-autorig-claude` 的部分源码，保留 [henceketh 的 MIT 许可证](skills/live2d-from-art/scripts/vendor/autorig/LICENSE)。该许可仅对应相应组件，不适用于角色形象和示例图。

示例图片用于讲解，不包含玫铃模型、原始分层、第三方参考角色、SDK 或个人 VTS 配置。提交问题请使用可公开的最小示例，避免上传私人立绘、账号或设备信息。

# 单独动作：九向、倾身、反向、慢眨、开口

当有可用 Core 报告、要检查过渡或添加可绑定的试动作时使用。仅对 `build_base.py` 或 `run.py` 生成的干净试样工作，新建独立副本；已有动作、姿势、表情、VTS 配置的正式模型请直接在源工程改动。不要在另一个同名模型旁边安装测试副本。输入文件须由自己控制，生成期间保持不变。

```sh
python scripts/practice.py pass02/Trial --probe pass02/review/probe.json --out audition01
python scripts/vts_plan.py audition01 --out audition01-plan
python scripts/check_package.py audition01 --report audition01-check.json
```

- 只生成实模存在、非物理输出的标准参数组合。模型入口的 `Practice` 动作组指向新生成的非循环 `.motion3.json`，原模型、报告和贴图不做原地修改。默认 60 次采样/秒，平滑起停，以中立值收尾。不是录像，不会自己播放，也不写全局按键。
- `StudyNine` 12 秒头部横转与俯仰，不接管身体；`StudyLean` 4.8 秒只变躯干；`StudyOpposite` 5.25 秒测反向；`StudyWink` 2.4 秒半睁和眨眼；`StudySpeech` 2.4 秒试开合与嘴角，不是元音识别。只有实际列出的文件可用。输入的正负方向由模型决定，按实测修。
- 加载后逐个触发。测试时控制其他输入不变，不把眨眼、口型或头部演示设置为待机。运行时须验证动作结束和中途停止都能释放面捕。若导出器或运行时不支持目标格式，保留试样并如实报告。

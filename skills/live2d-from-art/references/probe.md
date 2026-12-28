# 用本地 Cubism Core 测九向、歪头和肩颈

在项目目录用 Node.js 18+ 运行，不用装 npm 包。自备可信的官方 Cubism Core JS（可在 Node 中运行、内嵌 Wasm、支持一致性检查）。`--core` **会执行该文件**，不要使用模型包或陌生人附带的脚本。无需联网，不附带 Core、SDK 或模型。

```sh
node scripts/probe.cjs MODEL_DIR --core TRUSTED_CORE_JS --out overview.json
node scripts/probe.cjs MODEL_DIR --core TRUSTED_CORE_JS --map map.json --out detail.json
```

`MODEL_DIR` 顶层只放一个 `.model3.json` 入口，其 `FileReferences.Moc` 必须指向目录内的 `.moc3`。输出父目录须存在，报告必须是模型目录外的**新文件**。退出码 0 表示写出报告，不表示模型合格；2 表示输入、Core 或写入异常。报告含模型摘要、参数与网格 ID，建议只留在本地。

## 先看清单，再指定分件

首轮读 `parameters` 的完整参数 ID、范围、默认值和 `drawables` 的网格 ID、默认可见性。下例 ID 和坐标仅示意，按自己的清单替换。所有字段可选，不用的删去。

```json
{
  "groups": {
    "head": ["MeshHead"],
    "neck": [{"id":"MeshUpperBody", "box":[460,620,564,720]}],
    "shoulder": ["MeshSleeveA", "MeshSleeveB"],
    "collar": ["MeshTrim"],
    "ears": null
  },
  "set": {"ParamCostume": 1},
  "bodies": {
    "leanLeft": {"ParamBodyAngleX": -5, "ParamBodyAngleZ": -6},
    "leanRight": {"ParamBodyAngleX": 5, "ParamBodyAngleZ": 6}
  }
}
```

- 分件用 **Drawable ID**，不是显示名或 Part ID。耳朵可写 `"ears":["MeshEarA","MeshEarB"]`。整片衣服不等于颈部；合层时用 `box:[左,上,右,下]` 按画布左上原点、向右向下的像素框选。仅在默认姿态选一次，后续追踪同一批顶点。
- `null` 表示已确认无适用分件（`not_applicable`）；省略、空数组、找不到 ID、框内不足 3 点或无可见对照为 `not_tested`。`partial` 为部分覆盖。`measured` 仅表示有相应采样，不代表通过。对照两端均须有 Core 可见标记且不透明度 > 0.001；这不判断遮挡或贴图透明区。
- 默认找 `ParamAngleX/Y/Z`、`ParamBodyAngleX/Y/Z`。异名可加 `"axes":{"x":"Turn","y":"Pitch","z":"Tilt","bodyX":"Lean"}`，其余键为 `bodyY`、`bodyZ`，轴设 `null` 可禁用。`set` 固定服装等非姿态参数，一套一报。默认逐个身体轴取两端；`bodies` 替换这些对照，`{}` 只测默认身体。自定义值须在范围内，不能把头轴当身体输入。

## 怎么读数

1. 核对 `consistency`、`coreVersionHex`、`mocSha256` 和 `counts`。每帧重置参数，调用 Core 更新并复制真实顶点。`parameters[].endpoints` 单独比较该参数最小/最大值（覆盖同名 `set`），含隐藏网格，记录最大位移和不透明度差。零差不代表失效，可能需要联动、物理或中间键。
2. 头 XYZ 各取默认、最小、最大值去重，最多 27 姿态/身体。`tests.nine` 是默认身体、默认 Z 下的中心与八向对照，`roll` 是默认 XY 下的两侧歪头。`compared` 是有效对照数，`nonzero` 是有非零位移的次数。缺轴或单侧范围看 `axes` 和各项覆盖率。`tests` 看全体可见网格，确认头确实动了要另看 `groups.head.items`。
3. `fixedBody`：每个身体姿态下，与**同身体、默认头**比，查肩颈是否被转头带动。`varyBody`：与**同头、默认身体**比，查身体响应。分件汇总的 `frame` 可回查 `frames`、`bodies` 和 `items[].samples`；`ref` 是参照帧号，`null` 不是零位移。
4. 位移用模型 `PixelsPerUnit` 换算，不是窗口像素。`maxPx` 为最大同号顶点距离，`rmsPx` 为均方根，`dxPx/dyPx` 为质心位移（右、上为正）。耳部另报均方根半径变化率 `radiusChangePct` 和只消除平移、旋转后的 `rigidRmsPx`；汇总取绝对值最大的一帧，保留符号。

这里只测离散姿态的几何与不透明度，不运行物理、动作或渲染，不证明连续插值、穿帮、原画还原度或审美质量。阈值按项目约定，仍需看实际画面。

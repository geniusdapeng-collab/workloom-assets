# 工作台制作手册

运营先选用途、主体与素材，再在「制作」页选工序和参数。提交计划后，查看输入依赖、预算与缺口。只执行满足前提的分项。输出先保留为候选，复核后再放入档案。在本平台内，生成图片归发起制作的用户，平台不额外设置图片版权限制。人物、地点、包装和产品性能的事实依据仍需单独核验。

## 先选工序

| 需要做什么 | 工序与输入 | 交付 |
|---|---|---|
| 为原创讲解员定妆 | `character`，无需原片 | 固定造型、多角度表情和动作 PNG |
| 调姿态、调整口型 | `pose`，无需原片 | 一张关键姿态图、关节与相机数据 |
| 同一场景正反打和昼夜变化 | `scene`，无需原片 | PNG 套图，可附深度图 |
| 查看物件的各个方向 | `turntable`，无需原片 | 等角度转台 PNG 序列 |
| 交给三维软件继续设计 | `model3d`，无需原片 | 带顶点色、法线和锚点的 GLB |
| 在本机用描述出图 | `diffusion`，需要部署方预置模型 | 一张 512 × 512 的原创概念图 |
| 裁切、标注、做比例参照或去底 | `derive`，一张原图 | 派生图，去底另带遮罩 |
| 实拍商品与创意层同图 | `composite`，底图和 1–5 张前景 | 成品、差异图、前景、遮罩与可选阴影层 |
| 复核套图与连续性 | `inspect`，1–24 张图 | 联系表、逐图问题、昼夜与锚点比较 |
| 从动作帧提取轨迹 | `motion`，2–48 张连续帧 | 带跟踪点数据的 PNG 轨迹图 |
| 把动作演给原创角色 | `retarget`，1 张轨迹图或 2–24 张连续帧 | 逐帧姿态图、骨架映射和受限关节记录 |
| 混合人声和环境声 | `sound`，1–2 条 PCM WAV | 16 位 WAV、处理时长与峰值数据 |

工作台和接口使用同一份[工序目录](../assets/studio/__init__.py)。批量请求通过 `POST /v1/plans` 的 `outputs` 列表提交。下列短例可填入相应工序的参数对象。所有坐标按图片显示方向计算，左上原点，向右、向下为正。选区为归一化的 `[左,上,宽,高]`，保护区要求完整落在画布内。

### 城市科幻片的机位和昼夜核验

可以直接提交这份计划。一共渲染六张场景图，后续检查直接使用前一项产物。

```json
{
  "brief": "虚构的科幻观测站，比较昼夜正反打与侧面",
  "purpose": "preview",
  "outputs": [
    {
      "key": "station",
      "operation": "scene",
      "params": {
        "theme": "sci-fi",
        "seed": 7,
        "views": ["front", "side", "reverse"],
        "times": ["day", "night"]
      }
    },
    {
      "key": "continuity",
      "operation": "inspect",
      "dependsOn": ["station"],
      "params": {"requiredViews": ["front", "side", "reverse"]}
    }
  ]
}
```

- 主题模板包括科幻场站 `sci-fi`、农舍 `rural`、山峰 `mountain`、城市天际线 `city` 和节庆灯饰 `festival`。场景均为虚构。季节 `season` 可选 `spring`、`summer`、`autumn`、`winter`。
- 固定种子、季节与主题后，模型只构建一次。每个视角对同一几何体进行正交投影、深度测试、定向光照和阴影计算。更换时段保留锚点和视角。需要局部返修时原样保留模板参数，仅传待修的 `views` 和 `times`。
- 选用 `depth: true` 后，每张图紧跟一张 8 位相对深度 PNG，背景 0，远端 1，近端 255。深度图不用作独立机位。对这种输出做质检时，单独选择彩色图。
- 视角支持 `front`、`three-quarter`、`side`、`left`、`reverse`。角色用 `back` 表示背面。宽高 `width` 和 `height` 分别限制在 128 至 1536 像素。支持 `transparent` 透明背景。单次生成上限为 24 张主图且主图合计不超过 1800 万像素。

#### 自定义三维空间

使用 `layout` 可以替换模板，确定每件物体的尺寸、颜色和位置。世界坐标右手系，正 Y 向上，正 Z 面向正面机位。布局中 X、Y、Z 各轴完整包围范围分别为 −4 至 4、−0.9 至 2.7、−3 至 3。可置入 1–96 个部件，唯一编号以英文字母开头，最多 32 个字母、数字、下划线或短横线。尺寸按全宽、全高、全深填写，单轴至少 0.015。圆柱的 X 和 Z 直径需一致。各中心自动登记成可核验锚点。

```json
{
  "layout": [
    {"id":"floor","shape":"box","center":[0,0.1,0],"size":[6,0.15,4],"color":"#256077"},
    {"id":"mast","shape":"cylinder","center":[1,1,0],"size":[0.2,1.7,0.2],"color":"#184463"},
    {"id":"light","shape":"sphere","center":[1,2,0],"size":[0.44,0.44,0.44],"color":"#ffe39c"}
  ],
  "views":["front","side"],
  "times":["day","night"]
}
```

转台和三维导出均支持 `model` 为 `station`、`character` 或 `kettle`。选择 `station` 后可以传上面的同一份 `layout`，省略 `views`、`times` 和 `depth`。转台 `frames` 为 4–24，按从 0 度起的整圈等分角输出。模型文件只含本地几何数据，不拉取外部贴图。手冲壶基于原创搪瓷材质设计，转台结果不可替代实物型号的实拍证据。格式参照 [glTF 2.0 及 GLB 规范](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html)。

#### 识别错误曝光、位移与换景

`inspect` 返回的 `metadata` 包含以下几组记录。

| 记录 | 判断依据与使用方法 |
|---|---|
| `checks` 与 `gaps` | 每张图的尺寸、平均亮度、边缘方差、重复与异常原因。设置 `requiredViews`、`minWidth`、`minHeight` 后可直接追查缺口。同像素原片不会因换标签增加覆盖率 |
| `pairs` | 对同一机位各图进行两两比较。以 160 × 160 的灰度图检查边缘重合和曝光，默认边缘重合至少 0.62。日景均值减夜景均值低于 15 触发复核。同一时段亮度漂移大于 32 也需复核。分别可用 `minOverlap`、`minDayNightDelta`、`maxLumaDelta` 调整 |
| `pairs[].anchors` | 按机位填写 `{"anchors":{"front":{"门牌":[0.52,0.48]}}}`，在正面图的门牌周边以梯度模板搜索。局部位移大于归一化距离 `maxDrift`（默认 0.025）报告 `ANCHOR_DRIFT`。纹理不足或多个峰值接近，报告 `ANCHOR_UNCERTAIN` |
| `worldChecks` 与 `worldStatus` | 后台从原始场景制作记录恢复机位矩阵，把基准世界锚点重投影到其它视角，比对坐标、几何摘要和锚点遗漏。场景结构、世界坐标或投影发生变化时标出异常。普通上传照片缺少相机基准时显示 `unavailable` |

自行上传的照片应明确逐张填写 `views` 和 `times`，两者长度要与输入一致。服务端对带有原始机位和时段的场景记录提供缺省值。阈值供筛查，最终要由复核者核实朝向、遮挡、身份、真实性和适用范围。锚点使用双精度归一化相关计算，剔除方差接近零的候选，避免平坦区域参与峰值比较。实现见 [NumPy 滑动窗口](https://numpy.org/doc/stable/reference/generated/numpy.lib.stride_tricks.sliding_window_view.html) 和 [OpenCV 模板匹配](https://docs.opencv.org/3.4.2/df/dfb/group__imgproc__object.html)。

### 人物定妆、动作与重放

`character` 按表情、动作、视角顺序生成组合。固定同一 `seed` 和 `outfit` 以沿用外观，`outfit` 使用六位十六进制颜色。表情可选 `smile`、`neutral`、`surprise`、`focus`，动作可选 `stand`、`wave`、`present`、`reach`、`walk`。`pose` 支持 `leftArm` 和 `rightArm` 0–165 度、`mouth` 0–1、`yaw` −180 至 180 度。交互控制驱动原创角色的姿态。

1. 选择正面机位、同尺寸、动作间隔小的连续图片。对 `motion`，首帧可点选 1–32 个跟踪点。为了动作重放，按角色自身的左肩、左肘、左腕、右肩、右肘、右腕标出至少六个不同点。设置 `snapRadius` 为 0–20 像素，可自动把初始点吸附到附近纹理角点。
2. `motion` 通过金字塔光流做正反向跟踪。允许的往返误差 `maxError` 默认 1.5 像素。跟踪失效后点位留空，不推测其坐标。轨迹图可见最后一帧和运动轨迹，PNG 的 `WorkLoom.Motion.1` 文本块还保留各帧点位。请按原始素材相同的敏感程度保管。转码、裁切或截图可能丢失轨迹。
3. 将原始轨迹图送入 `retarget`，或直接送连续帧和首帧标记。用 `rig` 重排绑定，例如 `[3,4,5,0,1,2]`。按肩线抵消相机倾斜，计算四条手臂骨段方向，用角色自身的固定骨长重建三维动作。输出逐帧 PNG 及对应的 `angles`、`jointMap`、`limitedJoints` 和 `sourceFrame`。
4. 帧率 `fps` 支持 1–240，默认 24。`startFrame` 从 0 开始，`frames` 限 2–24，长轨迹可分段重放。`smooth` 在 0–1 之间调整中间帧平滑程度。丢点时只重放无缺失片段，或重新标定。此工序适用于正面上肢，不能从单机位求出全身真实深度、绕背动作和手指关节。

算法参见 [OpenCV 稀疏光流](https://docs.opencv.org/4.x/d4/dee/tutorial_optical_flow.html) 与 [Pillow PNG 元数据](https://pillow.readthedocs.io/en/stable/handbook/image-file-formats.html#png)。

### 商品照片与保护区

`derive` 接受一张原图。模式 `crop` 和 `detail` 按 `box` 裁切并保存像素平移。模式 `annotate` 绘制边框。`scale` 使用操作者输入的 `lengthMm` 作为框宽对应的实际毫米数。上传标定值需独立核证。模式 `cutout` 和 `white` 使用现成透明通道或去除连通到底片边缘的纯色背景，容差 `tolerance` 可取 0–128。毛发、半透明和反光边缘需要人工检查。裁切或加工破坏 `protect` 指定的区域时整项失败。

`composite` 的第一张输入是底图，随后每个前景对应一个 `layers` 条目，按从下到上排列。下面把第一个前景缩放到底图宽度的 40%，原图和两个前景分别保留独立引用。顶层的 `protect` 锁定底图范围，层内的 `protect` 锁定该层非透明区域。算法对比缩放后应保留的像素。如果上层或阴影更改了保护区，立即退回。输出包括成品、差异图、各前景及其遮罩和可选阴影。合成不自动证明握持姿态、商标清晰度或受力关系正确。

```json
{
  "protect":[[0,0,0.18,0.25]],
  "layers":[
    {"x":0.20,"y":0.10,"scale":0.40,"protect":[[0.40,0.40,0.20,0.20]]},
    {"x":0.68,"y":0.45,"scale":0.20}
  ],
  "shadow":0.2
}
```

### 声音制作

主轨和可选环境轨须为相同采样率的单声道或立体声，支持每条最长 60 秒、8–48 kHz 的 16 位 PCM WAV。只处理现有音频，未提供真人声音克隆。可先调整主轨 `startMs`、`endMs`，再调低频、高频、压缩阈值、压缩比、主轨增益与早期反射。背景轨从成品起点叠入，与主轨取重叠部分。最后统一淡入淡出和峰值限制。回执提供采样率、帧数、声道数、轨数、峰值与限幅量。峰值为数字采样峰值。

```json
{"startMs":100,"endMs":4000,"lowDb":-2,"highDb":1,"thresholdDb":-15,"ratio":2,"gainDb":2,"room":0.15,"bedDb":-18,"fadeMs":65,"peakDb":-1}
```

实现参照 [Python WAV](https://docs.python.org/3/library/wave.html) 与 [NumPy 实数傅里叶变换](https://numpy.org/doc/stable/reference/generated/numpy.fft.rfft.html)。

### 可选本地扩散模型

默认三维工序在 CPU 上直接渲染，离线可用。额外的 `diffusion` 只调用运营方准备的可信本地环境。模型权重不随仓库分发。使用受控的只读模型目录和单独的本地推理解释器，配齐 [Stable Diffusion 文生图管线](https://huggingface.co/docs/diffusers/api/pipelines/stable_diffusion/text2img) 所需组件，部署端应限制网络和进程资源。在线下载、远端付费回退和客户端指定路径均未开放。

- `ASSETS_DIFFUSION_DIR` 是含 `model_index.json` 的完整绝对目录，使用 safetensors 权重。拒绝目录内链接。
- `ASSETS_DIFFUSION_SHA256` 是审核后的目录摘要，取自 [model_hash](../assets/studio/diffusion.py)。计算时按相对路径排序，将每个相对路径的 UTF-8 字节、零字节和文件 SHA-256 的二进制值依次送入总 SHA-256。摘要改变后应先重新验证模型。
- `ASSETS_DIFFUSION_PYTHON` 是可选的解释器绝对路径。子进程只继承专用离线参数，独立临时目录，最长运行 300 秒。
- 传入 `prompt` 1–600 个字符，可选 `steps` 4–50 和 `seed`。输出概念图保留模型摘要、步数和种子。模型不可用时会报告失败。[本地加载参数](https://huggingface.co/docs/diffusers/api/pipelines/overview) 适用于支持该管线的本地模型。

## 限制与回归

单项每份输入最多 32 MiB、合计 64 MiB。图像接收单帧 JPEG、PNG、WebP，单张原图裁切与细节截取允许 2400 万像素、最长边 16384 像素。裁切结果以原像素密度导出，无损 PNG 超过 32 MiB 时需选择更小区域。其余图像工序每张至多 800 万像素、最长边 8192 像素，每组至多 2000 万像素。分层合成按底图像素数乘以「前景数 × 2 + 3」计量，上限为 1800 万，以限制多份图层同时驻留内存的开销。每份输出保留工序、配方摘要、顺序、输入摘要列表。

[制作工序测试](../tests/test_studio.py) 使用内存生成的色块、音调和原创几何，覆盖裁切、层级保护、定妆、GLB 结构、转台、声音、跨线程重现、越界和模型超时。[连续性测试](../tests/test_studio_continuity.py) 用有已知偏移的图形和六点动作，对比直接驱动与轨迹重放，并故意移动锚点和颠倒昼夜。模型超时是模拟测试，真实扩散模型的图像质量和推理速度须在目标机器另测。

# 在工作台找图和提取资料

## 按包装、地点或画面检索

在“专业搜图”输入文字，或选择一张工作区内的图片，用鼠标或触摸框选局部。框选对应用显示方向归一化后的左上角、宽和高。查找新版包装时，填写目标 SKU 和包装版，选“实拍”可以排除概念图。实拍、型号、包装、方向、最小尺寸属于硬条件。留白和构图属于排序偏好。

下面的 HTTP 请求体适用于已登录的工作区制作成员。图片 ID 要换成当前工作区的真实值。

```json
{
  "purpose": "preview",
  "scope": "workspace",
  "intent": "same-product-new-package",
  "reference": {"renditionId": "old", "regionNormalized": [0.2, 0.3, 0.5, 0.4]},
  "must": {"skuId": "ivory-350", "packId": "B", "origin": "photo", "view": "front"},
  "prefer": {"clearArea": "right"},
  "limit": 5
}
```

调用 `POST /v1/search`。省略 `scope` 将查询当前用途可用的已发版素材。制作成员可显式选择 `workspace` 加入草稿和原件，消费端无权切换到这个范围。对一张图片给出的 `score` 只适合与本次查询中的其他候选比较。查看 `signals` 和 `ranks` 可以追踪文字、概念、外观和局部几何的贡献。下载及使用走独立业务接口。

- `must` 逐字段匹配，缺值淘汰。容量支持 mL 和 L 换算。识别文字里的容量与结构化值矛盾时去除该候选，缺字仍需人工核对。新版包装检索排除与参考原件同摘要的文件。
- 在已发版库中搜索集合时，同步核对其引用成员的用途和访问状态。成员停用，或应用失去成员访问权限后，集合不再进入其候选列表。
- 中文相邻双字、产品编码、单位及中英概念词表共同召回。例如“丰收”能找到“稻田收割”。颜色、横竖构图及明暗也可以由图片估计。内置词表覆盖人物、商品和五个主题，开放域问题仍可能漏召回。
- 以图搜图先比较色彩分布、空间布局和方向梯度，再对前五项做 ORB 局部匹配，用几何一致的特征点数量辅助排序。弱纹理、透明商品和重复窗格尤其需要复核。近重复图靠后，并附 `nearDuplicateOf`。指定 `diverseViews: true` 时优先给出不同视角。
- 每次最多返回 100 项。每路候选上限 500。无附加条件的工作区纯文字请求，先按返回数的四倍取候选，每路至少 80 项。命中不足时扩至 500 项，响应通过 `candidateWindow` 标明本次窗口。档案按筛选条件取最近的主体及图像关联。工作区一般检索另用数据库索引召回原件，未索引的旧数据可先回填。若 `bounded` 为真，请结合主体或型号精确筛选。查不到候选时返回缺口，库内检索不会自行发送外部查询。

## 资料抽取

每条 `analysis.evidence` 包含原文、位置、摘录摘要及归一单位的候选值。机器输出的 `verdict` 为 `unverified`。同页多个规格需要在档案编辑器分别对应到具体商品。

| 输入 | 定位依据 | 限制 |
| --- | --- | --- |
| PNG、JPEG、WebP | 识别文本行或词、归一框、置信度 | 静态图片，至多 2400 万像素，最长边 16384 |
| PDF | 按物理页提取文字层，空页有明确提示 | 200 页，拒绝加密文件。扫描件另行上传图片识字 |
| PPTX、XLSX | 幻灯片部件号及段落、工作表部件号及单元格 | 不跟随外链，不执行公式，仅提取可读内容和带标记的公式缓存。部件号可能不同于显示顺序 |
| UTF-8 文本、CSV、HTML 快照 | 行、逻辑行列或正文行 | HTML 跳过脚本和样式。上限 200 万字节 |
| MP4 | 等距抽取 JPEG，记录请求时间码 | 依赖 ffmpeg 与 ffprobe。每次 1 至 8 帧，最长一小时。帧时间与解码器实际帧可能有偏差 |
| WAV | 采样率、声道、时长 | 校验 PCM 数据长度 |

文档总计上限 20 万个文字字符、2500 个非空证据项。PDF 解析在独立进程执行，设置超时，Linux 额外限制地址空间。处理陌生来源时应在资源受限的独立运行环境中部署。桌面 macOS 且安装 Swift 时默认用 Vision 识字，其他环境自动查找装有简体中文和英语数据的 Tesseract。部署变量 `ASSETS_OCR` 可设 `auto`、`vision`、`tesseract` 或 `off`。缺少识字后端、识别超时或低置信度在 `warnings` 中区分。没有识字结果不会被当成型号正确。

## 联网找图

在“制作中心”选择联网找图，填写公开检索词、来源和候选数。每次只发送选定的短词，不上传参考图、原图或完整任务书。单源每次最多 20 项，返回 `ok`、`empty`、`limited`、`unavailable` 或 `invalid-response`。限流保留建议等待秒数，无自动重试。点击导入时根据原作业、步骤和候选序号重新校验来源，保存原件、源页、作者及拍摄时间线索。没有下载链接的结果仍可作为来源线索。

导入使用固定 HTTPS 来源和路径，支持 Wikimedia Commons、NASA 图库及 Openverse 返回的部分 Flickr、Wikimedia、NASA 图床。默认直连并锁定校验过的公网 IP，拒绝跳转、非图片及超过 16 MiB 的下载。若受控环境必须经过本地代理，可在服务和作业进程设置 `ASSETS_DISCOVERY_PROXY`，只接受 `http://127.0.0.1:端口`。此时实际域名解析和出口控制也依赖代理。安装者须确保代理阻止私网目标。地址限制用于网络安全，没有图片版权证明步骤。Openverse 搜索使用 Openverse API，Openverse 未为本应用背书。

## 索引、切换与回滚

与媒体事务同步写入的 `visual_feature` 有租户和工作区行策略、成员外键、按工作区和词项建 B-tree 倒排表 `visual_term`、284 维视觉向量。初次建库 `ASSETS_PGVECTOR=auto` 优先启用 pgvector。`required` 要求有该扩展，`off` 可在新库启用 bytea 和分块 NumPy 精确计算。已有表保留原格式。默认采用精确检索。新建或维护索引时显式设置 `ASSETS_SEARCH_ANN=on` 可创建并使用 HNSW，若过滤后候选不足会用精确检索补齐。近似结果即使数量足够也可能漏召回，上线前应与精确结果按工作区对照。

管理员用 `GET /v1/index` 查看当前索引、最新 epoch、存储方式及各代条数。以下动作按顺序提交至 `POST /v1/index`。每个新批次使用新的幂等键，重试同一批次保留原键。

1. `{"action":"build","target":"detail-v1","limit":250}` 每次回填一批。直到 `complete` 为真。已有原件缺少基线索引时，先用同样方式构建 `balanced-v1`。
2. `balanced-v1` 保留原权重，`detail-v1` 额外强调边缘方向。可用内部管理员接口 `index.nearest(..., generation="detail-v1")` 在相同输入、相同权限下比较两者。
3. `{"action":"activate","target":"detail-v1","epoch":1}` 中 epoch 取当前值。候选未建齐或版本变化则拒绝。切换期间新增媒体同时写入生效代与备用代。
4. 需要回退时提交 `{"action":"rollback","epoch":2}`，同样按当前版本检查，旧版同步保留新增素材。切换动作写入工作区事件。

## 训练领域检索模型

适合有专门命名的产品配色或重复构图。每个训练样本是一段描述与对应图像特征。模型用岭回归把中英文字特征映射到视觉空间，参数规模固定。训练数据应与部署服务的可用数据范围一致。不要在共享部署中加载某个客户独有的模型。

```python
from pathlib import Path

from assets.discovery import DomainModel, extract

samples = [
    (name, extract(Path(file).read_bytes(), "image/png", ocr=False)["features"])
    for name, file in [("绯霞", "red.png"), ("靛潮", "blue.png")]
]
model = DomainModel.train(samples)
with Path("shade.bin").open("xb") as out:
    model.save(out)
print(model.version)
```

部署时设置 `ASSETS_RETRIEVAL_MODEL` 为权重文件路径，`ASSETS_RETRIEVAL_DIGEST` 为输出摘要。只读固定长度的数值参数，摘要不一致则停止加载。重排结果附带版本标识。恢复原配置可移除上述变量，重启服务。样本上限为 4096，示例仅演示训练和运行，发布前应留出不同拍摄批次验证。

## 自管检索分片

每个检索进程使用同一私密环境变量 `ASSETS_SEARCH_KEY`，至少 32 个随机字节。独立节点只启动评分接口，不配置业务库和对象仓库凭据。在受控网络的各台机器上，执行 `uvicorn assets.discovery.cluster:create_worker --factory --host 127.0.0.1 --port 8841`，经本机 TLS 代理对同一工作区的检索服务开放。主服务通过 `ASSETS_SEARCH_WORKERS` 配置逗号分隔的根地址。跨机必须 HTTPS。不要使用第三方公共节点，向量也属于受限数据。

候选先按业务权限、工作区和必要条件筛选，再把查询向量和候选矩阵分片发送。接收端验证签名、时钟和长度，只返回分数，调用端校验响应签名。失败的分片本地精确计算，`engine` 标记 `local-fallback`。未配置地址时在本机运行。分片扩展的是候选评分，持久索引仍由 PostgreSQL 托管。

## 复核入口

- [Pillow 图像说明](https://pillow.readthedocs.io/en/stable/reference/Image.html)、[Apple Vision](https://developer.apple.com/documentation/vision/vnrecognizetextrequest)、[Tesseract TSV](https://tesseract-ocr.github.io/tessdoc/Command-Line-Usage.html)、[pypdf 文字提取](https://pypdf.readthedocs.io/en/latest/user/extract-text.html)、[FFmpeg 协议控制](https://ffmpeg.org/ffmpeg-protocols.html)
- [Commons 搜索](https://www.mediawiki.org/wiki/API:Search)、[Imageinfo](https://www.mediawiki.org/wiki/API:Imageinfo)、[NASA 图库 API](https://images.nasa.gov/docs/images.nasa.gov_api_docs.pdf)、[Openverse API](https://api.openverse.org/v1/)、[Flickr 图像地址](https://www.flickr.com/services/api/misc.urls.html)
- [OpenCV 特征匹配](https://docs.opencv.org/4.0.0-beta/dc/dc3/tutorial_py_matcher.html)、[PostgreSQL 行级安全](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)、[行安全与查询规划](https://www.postgresql.org/docs/current/rules-privileges.html)、[pgvector 检索及过滤](https://github.com/pgvector/pgvector#filtering)
- [Uvicorn 启动参数](https://github.com/Kludex/uvicorn/blob/main/docs/settings.md)、[单机压力测试](load.md)
- [抽取测试](../tests/test_discovery_documents.py)、[检索与分片测试](../tests/test_discovery_retrieval.py)、[联网接口测试](../tests/test_discovery_sources.py)、[索引切换测试](../tests/test_index_discovery.py)

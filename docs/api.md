# 接入手册

服务启动后访问 [OpenAPI 路由](http://127.0.0.1:8790/openapi.json)。业务路径以 `/v1/` 开头。客户端带 Authorization Bearer 和 JSON 请求体。所有 POST、PATCH 提交独立的 Idempotency-Key，可使用 UUID。相同操作重试沿用原键和原参数。工作区与应用由登录身份决定。身份创建接口只保存令牌摘要。GET 列表常用 limit 和 cursor，默认 50，最高 100。

## 业务接口

| 方法与路径 | 必填或关键参数 | 返回 |
| --- | --- | --- |
| GET me | 当前访问令牌 | 身份、用途、租户、工作区、验签公钥 |
| POST uploads → POST uploads/{id}/complete | name、mime、bytes、sha256、origin，可选 source。第二步传 base64 | uploadId → renditionId、analysis、摘要、重复来源。单份上限 32 MiB |
| GET media/{id} 和 GET media/{id}/file | 工作区成员 | 元数据或校验后的原件。应用和伙伴通过包取件 |
| POST assets · PATCH drafts/{id} | kind、name、content。编辑时 If-Match 带 etag | assetId、draftId、hash、etag、gaps |
| POST batch | items 每项有 draftId、etag、fields 和可选 owner | 原子更新多个草稿 |
| GET assets · GET assets/{id}/revisions | q、kind、status、owner 等 | 当前资料及历史快照 |
| POST assets/{id}/restore · POST assets/{id}/disable | revisionId、etag 或停用 reason | 新草稿或停用状态 |
| POST revisions/{id}/withdraw | 发布版本号及 reason，仅访问管理或管理员 | 单版撤回记录。停止该版新供数与关联授权，保留原快照和其他版本 |
| POST reviews → POST releases | draftId、hash、purposes。复核带 decision、checks、note。发布带 reviewId 和 previousRevisionId，首版为 null | reviewId → revisionId、seq |
| POST plans → POST jobs | brief、purpose，可选 outputs、assetId、themes、hardConstraints。提交带 planId、planHash、selectedItems、budgetRef | 预案与缺口 → 202 作业 |
| GET jobs/{id} · GET receipts/{id} | 任务或回执编号 | 逐项状态、文件、执行摘要和费用 |
| POST jobs/{id}/cancel、retry、reconcile | 取消和重试带 reason。未决核销带 key、outcome、actualMinor、evidence | 状态和剩余预占 |
| POST search | purpose、text、must、prefer、reference、scope | eligible、status、gaps。精确条件先于排序 |
| POST imports | 联网检索的 jobId、key、index，索引从 0 开始 | 来源、媒体、分析与派生入口 |
| POST grants · POST grants/{id}/revoke | targetId 为发布版编号，另需 consumer、purpose、until。可限 actor、contextRef、fields、roles、channel、region、provider。收回带 reason | 应用访问及状态 |
| POST requests · POST requests/{id}/decide | 伙伴提交 revisionId、purpose、contextRef、note。受理人填 decision、note，同意时填 until | 申请和决定 |
| POST resolve → POST packages | purpose、contextRef、items、capabilities → resolveId | ready、partial、blocked → 包及清单签名 |
| POST packages/{id}/authorize | manifestHash、useId、actionHash | 120 秒取件决定和受众限定文件路径 |
| POST usages · GET impacts | decisionId、stage、resultHash。反查指定 revisionId、renditionId 或 grantId | 使用回执和受影响记录 |
| GET events · GET alerts | 增量事件游标或提前提醒 days | 递增事件、到期访问与事实 |
| POST supplements · GET supplements · POST supplements/{id}/reply | assetId、contextRef、purpose、note、可选 role。回复带 note 和可选 revisionId | 缺件请求与候选回复。消费端显式采纳 |
| POST legacy | instance、legacyKind、legacyId、legacyVersion、profile | 旧身份与新草稿映射。不同内容不能占用同一历史编号 |
| GET cases · POST evaluations · POST evaluations/{id}/vote | cases 为题号数组。投票带 ballotId、passed、minutes、note | 隐藏分组的试题和结案指标 |
| GET capabilities · GET/POST index、budgets、identities | 工序、检索索引、费用和身份管理 | 可用操作、费率、索引代次、额度或成员 |

错误结构包含 code、message、requestId、issues、retryable。401 要求重新认证，403 表示访问范围或预算不足，404 表示不可见，409 处理冲突，412 应重新获取草稿，413 超出大小，415 格式不支持，422 参数或必要条件缺失，429 附退避时间，503 服务或校验不可用。

## 批处理、MCP 和应用接入

把服务地址与独立应用令牌通过环境变量 ASSETS_URL 和 ASSETS_TOKEN 传入客户端。需要固定验签公钥时设置 ASSETS_PUBLIC_KEY。禁止将令牌写进 JSON 样例或命令行参数。以下为查看身份、按用途查找和启动 MCP 的命令。

```sh
uv run --frozen python -m assets.cli me
uv run --frozen python -m assets.cli search --json examples/search.json
uv run --frozen python -m assets.mcp
```

批量入口 `python -m assets.cli batch --json 文件` 接收对象数组。各项填写 command、key、body，可用 etag 指定草稿编辑。command 可写任意业务路径或 upload、verify、fetch。批量顺序执行，出错停止，修复时沿用未改变行的 key。独立写入前把重试键记在调用方的安全任务记录中。

MCP 使用 [stdio](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) 和 [tools/list、tools/call](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)。允许的工具随身份变化。返回摘要和受控引用，不返回原始媒体字节或可直连下载的私有路径。客户端调用与协议边界见 [mcp.py](../assets/mcp.py)。

[EditSource 和 catalog_page](../assets/consumers.py) 是可单独运行的下游接入实现，具体调用见[双消费端测试](../tests/test_consumers.py)。消费端取件先验签，再按序核对每个文件的大小和摘要。Edit 本地按工作区、项目、镜头和制作轮次锁定清单。legacy 只读原项目，shadow 只比较，assets 为新项目锁定版本。更改意图需要显式新轮次。真实生产请求仍由接入的 Edit 系统编译、监制与提交，适配器不触发视频订单。图文端只获取指定商品事实与图片，生成独立的内部 HTML 预览页。

示例中的通道描述只适用于本仓适配器。local-layered 用于本地按序组合，不声明某一外部视频供应商接受任意三类参考图。此仓不会自动改动其他项目、迁移私库或切换已启动的生产订单。


## 对账与边界

- 申请外部访问必须使用具体项目，不能把项目写成通配符。授权时如果字段或媒体用途为空，表示该维度不限制。实际取件时留空表示不索取该维度的内容。单个请求需符合同一份有效访问记录。
- 预检可以按精确 revisionId 取历史版本。未指定版本时按当前发版指针查找，当前版已撤回时返回缺项，不静默降级到另一版本。按名字或别名解析只匹配发布快照。同名时需指定编号。撤回不删除原件和历史项目，不影响内部图片加工。
- 用原幂等键查询旧预检、签名包和使用决定时会重查撤回和事实有效期。旧决定到期后，使用同一 useId、actionHash 和清单，另给新的请求号申请新决定。外部制作必须继续沿用原订单的请求号并查单。
- EditSource 和 CLI fetch 的缓存目录需要当前用户独占，目录权限为 0700，拒绝符号链接。MCP 中制作申请、补件、组包和复核工具需要显式非空 key。同一调用重试时保留原值。

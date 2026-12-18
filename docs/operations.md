# 运行与维护

## 单机

使用 README 的本机入口。数据目录需要只归当前系统用户访问，启动器会校验权限。套接字位于权限为 0700 的临时目录，数据库禁用 TCP 监听。管理员访问文件与清单签名密钥均在工作目录之外或被忽略的私有目录中保存。每套工作区单独保管。不要使用 root，勿将该目录放入公开站点。

## 独立部署

为每个服务部署独立的数据库。创建所有者与应用登录角色，应用角色不得是所有者成员、超级用户或带有创建角色、绕过行级安全的权限。使用受信的环境注入机制提供下列参数。只在首次初始化或升级窗口给迁移进程所有者连接。先将 `ASSETS_OWNER_DSN`、`ASSETS_RUNTIME_ROLE`、`ASSETS_FIRST_ADMIN` 注入一次性进程。初始管理员密钥应为至少 32 字节的密码学随机数的十六进制表示。

```python
import os
from assets.core import bootstrap, migrate

owner = os.environ["ASSETS_OWNER_DSN"]
migrate(owner, os.environ["ASSETS_RUNTIME_ROLE"])
bootstrap(owner, "tenant1", "studio1", "owner", os.environ["ASSETS_FIRST_ADMIN"])
```

迁移可重入。bootstrap 每个工作区仅执行一次。后续用户从管理界面创建。每一行的租户和工作区由已认证身份确定。运行角色仅由受信的服务使用，不向下游或终端用户发放数据库凭据。HTTP 身份与数据库角色是两个不同层次。签名密钥只给 API 进程，另行封存验证公钥和历史清单。

| 运行参数 | 用途 |
| --- | --- |
| ASSETS_DATABASE_URL | 应用角色的连接串。跨主机使用经过验证的加密连接 |
| ASSETS_HOME | 私有文件目录。API 和执行器共享同一个支持硬链接的卷。数据库保存对象摘要和租户作用域 |
| ASSETS_SIGNING_KEY | 服务独立的 Ed25519 原始私钥，32 字节，以 64 位十六进制提供。不可放进前端或镜像 |
| ASSETS_COSTS | 可选 JSON 对象，如 `{"scene":5}`。按工序每次成功执行的内部分摊成本记人民币分。默认本机工序计零 |
| ASSETS_OLLAMA_MODEL | 可选，仅使用本机已安装的离线模型，见生产手册 |
| ASSETS_PGVECTOR | 见检索手册。可强制要求扩展，未启用时仍可进行本地精确检索 |

```sh
uv run --frozen uvicorn assets.server:app --host 127.0.0.1 --port 8790 --no-access-log
uv run --frozen python -m assets.worker --tenant tenant1 --workspace studio1
```

API 前配置负责 TLS、请求体上限及登录限速的反向代理。静态资源和 API 同源。明确设置出站网络规则，仅开放本次部署使用的检索来源。按工作区启动 worker。可分别指定 `--queue search`、`--queue render`、`--queue qa`，三类都要有处理者，也可保留不指定队列的通用执行器。各进程有独立连接池，先核算数据库连接和机器内存再增开进程。每个作业同一时间只执行一个步骤，多个作业可并行。

## 运维规则

- 收到超时先用原幂等键和原请求查询。队列租期为 15 分钟。中断后标记未决，预占仍计入余额。管理员凭原执行记录在任务详情按“未受理”或“已对账”处理。未决不会自动再投。普通失败允许一次定向重试。
- 费用表只用于已知上界的内部记账。内置连接器不携带付费生成服务凭据。部署者不得将未知单价的收费代理伪装成本机免费模型。视频项目使用补件请求传递原账本引用，不会替上游预占远端视频费用。
- 在停写窗口做[备份演练](backup.md)。数据库记录失败后可能遗留无引用的对象。先与元数据、在途作业以及备份比对后再按部署方保留策略处理。服务不会自动清退客户原件。
- 轮换身份先创建新身份，验证允许范围，再停用旧身份。应用凭据只存摘要。不得把旧权限、旧签名决定、现有本地文件当作新项目的访问依据。实际已下载副本须由消费方处理，平台记录处理回执。

设计参考 [PostgreSQL 行级安全](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)、[Psycopg 连接池](https://www.psycopg.org/psycopg3/docs/advanced/pool.html)、[Ed25519](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/) 和 [uv 锁定与同步](https://docs.astral.sh/uv/concepts/projects/sync/)。

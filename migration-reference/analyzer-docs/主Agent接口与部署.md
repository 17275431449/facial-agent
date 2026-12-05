# 主系统调用与独立部署

当前服务接口版本为2.0.0，只开放受服务签名保护的 `POST /internal/v2/analyze`。前端位于独立 [`apps/facial-console`](../../../apps/facial-console/README.md)，访问 Node 业务 API；Python 不托管网页。旧 `/v1/analyze`、`/api/analyze` 和 Base64 输入/输出已退役，没有旧格式兼容旁路。

实现基于本地 `origin/facial-agent` 追踪提交 `006a0c7b` 加主系统适配；远端 HEAD 尚未重新核验成功。资料仍为演示用途，知识入库、模型输出或测试通过均不产生临床/业务批准。

## 身份与职责

Node 是客户独立分析授权、机构/团队、任务、照片归属、幂等、业务持久化与交付真源。主 Python 验证 Node 的授权快照和图片，再调用本服务。本服务执行定位、视觉观察、知识召回后的语义复核、绘图和报告，不写业务表，不持有 OSS 写入凭据。

外部请求携带 `Authorization: Bearer <service-token>`。签名沿用主系统 HMAC-JWT 协议：`HS256`、`typ=HMAC-JWT`、audience为 `huamei.facial-provider`，绑定 `tenant_id=institution_id` 与原始请求体 SHA-256；签名有效期最多120秒。共享密钥仅后端持有，调用方在完成前置图片校验后才签发令牌。令牌和请求内授权 ID 都不能替代 Node 当前业务授权。

另外携带 Node 为本次执行签发的 `artifact_token`，只允许向固定部署的二进制接口上传这次执行的已绑定图片产物。它不能建任务、改变客户授权、选择对象键或提交分析完成结果；Node 每次上传重验当前任务与接待/授权状态。

## 请求契约

```http
POST /internal/v2/analyze
Content-Type: application/json
Authorization: Bearer <service-token>
```

| 字段 | 要求 |
| --- | --- |
| `schema_version` | 固定 `huamei.facial-provider-request.v2` |
| `institution_id` | Node 绑定的机构标识，与 `knowledge_ref.tenant_id` 一致 |
| `request_id`、`execution_id` | 同一个本次执行 UUID，不能由浏览器创建授权 |
| `job_id`、`authorization_id` | 当前任务与独立授权 UUID |
| `expires_at` | 带时区的 ISO 时间，不超过 Node 授权期限 |
| `artifact_token` | 本次执行的限时上传 capability；禁止日志、持久化或模型可见 |
| `photos` | 按输入顺序1–3项，`photo_id` 唯一 |
| `photos[].photo_id` | Node 的稳定附件 ID，响应按原 ID 关联，不重排/重新编号 |
| `photos[].image_url` | 私有 OSS 短时 HTTPS URL，必须在精确主机白名单中 |
| `photos[].sha256` | 实际图片原字节64位小写SHA-256 |
| `photos[].mime_type` | `image/jpeg` 或 `image/png` |
| `knowledge_ref` | 必填 `knowledge_domain=facial_analysis`、可信机构、`index_id`、`binding_version`、`knowledge_purpose`、`manifest_sha256`、`embedding_model`、`revoked_item_ids`、带时区的 `now` |
| `message`、`focus_areas` | 可选客户需求与重点；仅作为不可信背景，不可覆盖观察规则 |
| `age`、`budget` | 可选辅助信息；年龄0–120整数，预算非负有限数值，不能据此虚构价格/适用性 |

每张≤5 MiB、短边≥480像素、≤2000万像素，静态 JPEG/PNG；JSON体≤128 KiB。服务下载并验证实际 MIME、hash、完整解码和尺寸，拒绝动画。下载禁止重定向、IP字面量、用户凭据、非标准端口、非白名单主机和环境代理。格式、hash与主体关联不能由声明值代替。

全部输入完成大小校验后才允许调用模型。模型预处理保持原方向处理逻辑，移除 EXIF 并缩放到1600×1600边界，生成 JPEG，经 Node 上传取得短时 URL后发给模型；不会把源图、预处理图或结果图转换为在线 Base64。

## Node 图片产物接口

部署变量 `FACIAL_ARTIFACT_ENDPOINT` 固定指向 Node 的 `/internal/v1/facial-artifacts`，不从请求读取任意上传/回调地址。

```http
POST /internal/v1/facial-artifacts
Authorization: Bearer <artifact_token>
Content-Type: image/jpeg
X-Facial-Institution-Id: <institution_id>
X-Facial-Request-Id: <request_id>
X-Facial-Job-Id: <job_id>
X-Facial-Execution-Id: <execution_id>
X-Facial-Authorization-Id: <authorization_id>
X-Facial-Photo-Id: <photo_id>
X-Facial-Purpose: model-input
X-Content-SHA256: <实际二进制摘要>

<原始图片二进制>
```

`purpose` 只允许 `model-input`、`result-original`、`result-annotated`。Node 核验 capability、当前任务/执行/授权、照片绑定、MIME/摘要/大小后上传私有 OSS，再持久化对象引用；同一执行/照片/用途不同内容冲突时拒绝覆盖。返回值仅为 `{image_url, sha256, mime_type, size_bytes}`，Python核对响应与上传字节一致才继续处理。

这是业务桶唯一写入路径；Python只有受限执行 capability，没有 OSS AK、STS 或桶级权限。产物数据库记录、过期清理与撤回属于 Node；删除先持久化意图，再由删除 Worker 物理清理。仍有 artifact 引用或引用查询故障时，不进行物理删除。孤儿对账需要明确停止写入，保留其他机构与历史引用。

## 响应与状态

响应 `schema_version=huamei.facial-provider-response.v2`，带回机构、请求、任务、执行、授权身份，保留输入顺序。`images[].photo_id` 为原附件 ID，`image_index` 从0开始；报告展示号从1开始。

每图包含 `state_code`、`message`、`photo_condition`、`finding_count`、`annotated_count`、`annotation_status`、`knowledge_status`、`knowledge_items`、`unmatched_findings`、`image`、`report` 和 `warnings`。整批包含 `state_code`、去重后的 `state_codes`、`partial_success` 与汇总 `report`。完整结构见 [OpenAPI](openapi.json) 和 [跨服务契约](../../../packages/contracts/README.md)。

| 状态 | 含义 |
| --- | --- |
| 1 | 有明确可见问题的成功分析 |
| 2 | 检测到人脸但无法可靠定位 |
| 3 | 本地未检测到可靠人脸 |
| 4 | 本地检测到多人脸 |
| 5 | 本地定位通过，但模型认为无法可靠观察 |
| 6 | 可观察，没有识别出明确问题 |
| 7 | 图片或输入参数不符合要求 |
| 8 | 模型输出不符合结构/校验要求 |
| 9 | 模型、检索、图片产物服务等执行失败 |
| 10 | 分析服务未就绪或初始化失败 |

`photo_condition` 独立区分可观察、局部可观察、无法定位、未检出人脸、多人脸、模型无法观察、无效文件；检索后失败可以保留已完成的照片情况判断，不能虚构已完成观察。

有状态1时整批为1；否则按输入顺序选择第一个非6状态，全为6则为6。`partial_success` 仅在有状态1且存在其他状态时为真。多张局部可观察的成功照片不会仅因局部遮挡被判整批部分成功。

图片返回 `image_url/sha256/mime_type/size_bytes/kind`。`kind=annotated` 必须对应实际有效标注；绘图失败、没有适用轮廓或没有问题时返回 `kind=original`，保留原图真实 MIME和hash，不能伪装标注成功。状态7–10不返回图片、知识条目或未匹配观察。

知识命中保留实际采用的知识条目与每张照片的观察，未匹配问题不生成成因/方案。整批按知识部位与模块归组，保留多图/左右侧观察，公共方案只列一次；0.75是模型语义复核采用阈值。不得通过解析报告标题猜测状态或知识来源。

## HTTP、并发与恢复

| 响应 | 调用方处理 |
| --- | --- |
| 200 | 读取完整业务状态，不能把HTTP成功等同于分析成功 |
| 400/413/415 | 请求不合法、过大或类型不符；修正后需由Node重新核验授权 |
| 401 | 服务签名/作用域无效，不调用图片或模型 |
| 429 | 本进程正处理一批；`Retry-After: 5`，由Node调度决策，不做客户端盲重发 |
| 503 | 分析服务未就绪；不伪造无问题或成功报告 |

单进程最多1批，批内最多2图；浏览器/调用方断开不会释放仍在执行的同步模型线程。SIGTERM等待在途处理后关闭定位器。模型请求、图片读取、检索与授权各有期限；超时或断连可能意味着执行结果未知，禁止自动重新提交同一业务动作。Node的持久租约与结果身份决定恢复，不以HTTP重试代替幂等。

主 Python `/internal/v2/face-analysis` 另有独立2槽准入，不占普通Turn槽；断开会取消它的下游HTTP等待并返回固定取消错误，超时/网络异常与提供方业务状态分别保留。

## 数据与发布

普通业务记录、版本化知识和pgvector共用主PostgreSQL数据库，按schema、机构授权与受限角色隔离；“共库”不意味着共享账号或共享医院数据。独立服务经主Python检索接口获取固定版本，不直接访问业务表。Node绑定索引，浏览器和模型不能选择索引。

20条原始演示知识与4模块方案保留原字节、hash和来源revision；通过显式一次性导入进入主仓内容/构建流程，ready后绑定。演示用途只允许明确的非生产配置。旧 `migrations/001_demo_knowledge.sql` 不修改、不直接应用到主业务库；旧独立库读取只用于显式迁移核验。正式内容审批与知识发布资格仍须独立完成。

部署使用 [独立 Dockerfile](../Dockerfile)，Python3.12和带SHA-256的依赖锁；本轮镜像验证目标仅为 `linux/amd64`，必须显式选择该平台，不能在 MediaPipe 安装失败时跳过定位功能。服务启动配置及知识 dry-run、导入、构建、绑定命令见[README](../README.md)；前端、Node runtime、主Python、独立Python各自部署，只有Node拥有业务桶写入凭据。上线需同步跨语言契约、主仓增量迁移、签名配置、OSS主机白名单和固定内部地址，再验证员工授权、撤回、超时、结果原图/标注图区分与删除恢复。

本轮离线与独立临时库测试不等同于Linux目标环境、真实模型、真实OSS、真实客户照片或渠道发送验收；也不代表已经部署。现行业务规则以主仓[架构](../../../docs/architecture/CURRENT_ARCHITECTURE.md)、[回复与SOP](../../../docs/architecture/CURRENT_REPLY_AND_SOP.md)及[当前状态](../../../docs/dev/CURRENT_STATUS.md)为准。

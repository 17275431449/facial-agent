# 独立面部分析智能体

从华美项目的面部分析子智能体复制并独立化。新项目可独立启动网页、Node 业务 API 和 Python 分析服务，不调用原项目的 Node 或 Python 应用服务，不使用其会话、客户档案或登录系统。

## 技术栈与职责

- 网页：React、TypeScript、Vite、Ant Design、TanStack Query、Zustand。
- 业务 API：Node.js 22+、NestJS、Fastify、TypeScript，负责登录、授权确认、任务队列、图片存储与结果持久化。
- 分析服务：Python 3.12、FastAPI、MediaPipe、Pillow，复用原来的视觉分析、语义复核、部位标注、多图结果和报告生成。
- 数据：使用主项目同一个 PostgreSQL 实例；新项目的任务、报告及图片引用位于独立 `facial_standalone` schema。`facial_app` 与 `facial_reader` 是独立受限账号。
- 向量：只读复用主项目 `facial_analysis` 域的已绑定 pgvector 索引，严格核对索引的向量模型和 1024 维配置；不重建、不切换主项目索引。
- 图片：使用私有阿里云 OSS，新项目必须使用自己的对象前缀。Python 只接收图片 URL 与读取范围，不接收 OSS 写密钥。

## 从 GitHub 下载后运行的前提

本仓库提供应用源码和依赖锁定文件，不包含运行凭据、业务数据或已构建的知识索引。当前版本适用于已获授权访问兼容华美知识数据库的部署环境，尚不支持在一台只有空 PostgreSQL 数据库的新电脑上直接完成初始化。

运行者需要自行准备以下条件：

| 条件 | 要求 |
| --- | --- |
| 运行环境 | Node.js 22+、npm、Python 3.12；Linux 原生库和字体可参考分析服务 Dockerfile |
| 知识数据库 | 可访问的 PostgreSQL/pgvector，包含原项目的 `rag` 索引表、面部索引绑定、知识治理状态和 `public.huamei_current_tenant()` 函数；已有就绪的 `facial_analysis` 索引及匹配的字段解密密钥 |
| 向量模型 | 自己有权使用的 API 凭据，模型、1024 维配置和查询指令必须与已有知识索引一致 |
| 视觉模型 | 自己有权使用的 API 凭据、准确的模型 ID 和接口地址；需实际验证图片 URL 输入与聊天补全调用 |
| 图片存储 | 自己的私有阿里云 OSS Bucket、独立对象前缀和相应访问凭据 |
| 应用配置 | 本地 `.env` 中的数据库账号、登录密码、签名密钥、报告加密密钥和中文字体路径 |

`db/001_standalone.sql` 只创建独立业务 schema，并引用已有知识表；`npm run setup` 不会建立或填充原项目知识库。Docker Compose 也不会自动部署数据库、导入知识或创建 OSS Bucket。测试 fixture 和 `migration-reference` 不是运行时知识库。

若要面向没有原项目数据库的下载者交付，还需完成可分发知识资料的准备、数据库与索引初始化流程，并在全新环境验证。当前版本没有本地文件存储、模拟模型或旧知识库的运行回退。

演示索引会在页面显示演示资料说明，不能作为正式业务验收。构建和离线测试通过也不代表真实模型、OSS 或完整分析链路已验证，已有验证记录见 [VALIDATION.md](VALIDATION.md)。

## 首次准备

先准备 Node.js 22+ / npm 和 Python 3.12。源码方式支持已具备原生依赖的本机；Linux 容器使用下面的 Docker 路径。

```bash
git clone https://github.com/a1621577494-dot/facial-agent.git
cd facial-agent
npm ci
python3.12 -m venv services/analyzer/.venv
services/analyzer/.venv/bin/python -m pip install --require-hashes -r services/analyzer/requirements-test.lock
```

首次没有 `.env` 且已获授权使用原项目知识数据库时，可只读导入对应部署的配置。将下例路径替换为实际文件；不需要复制原项目应用源码。执行 `--apply` 会连接同一数据库，创建新 schema 和两个新角色；不修改主项目文件、业务表内容或知识索引。账号已存在时校验当前凭据，不重置密码。

```bash
npm run setup -- --source /path/to/authorized-deployment.env
npm run setup -- --source /path/to/authorized-deployment.env --apply
```

`--source` 只用于第一次初始化，运行服务不会再读取这个路径。它导入现有机构、字段解密密钥和向量模型配置，并生成独立登录密码、报告加密密钥和服务签名密钥，保存为权限 `0600` 的 `.env`。数据库管理凭据不会写入 `.env`。已有配置下应用新项目建表脚本时，通过受控终端环境提供 `SETUP_DATABASE_URL`，再运行 `npm run setup -- --apply`。

从 GitHub 下载不会获得 `.env`。运行凭据需由运行者配置或由数据库管理员通过受控渠道单独提供。已经有本地 `.env` 时保留它，不再执行首次导入，也不要用示例覆盖。不要将本机 `.env`、模型密钥导出 CSV、数据库备份或真实照片上传到 GitHub。

## 补齐配置

编辑本项目 `.env`，检查下列项目。不要将密钥提交到版本库或发送到聊天中。

| 配置组 | 需要填写的内容 |
| --- | --- |
| 视觉与语义复核模型 | `VISION_BASE_URL`、`HAI_MODEL`、`HAI_API_KEY`，要求模型支持图片 URL 与聊天补全接口 |
| 图片存储 | `HUAMEI_OSS_ENDPOINT`、`HUAMEI_OSS_PUBLIC_ENDPOINT`、`HUAMEI_OSS_REGION`、`HUAMEI_OSS_BUCKET`、`HUAMEI_OSS_ACCESS_KEY_ID`、`HUAMEI_OSS_ACCESS_KEY_SECRET` |
| 对象隔离 | `HUAMEI_OSS_PREFIX`，默认 `facial-standalone/local`，使用只授权该前缀的 RAM 凭据 |
| 中文字体 | `FACIAL_FONT_PATH`，填写可读的中文字体文件路径；Linux 镜像已安装 Noto CJK |
| 工作台密码 | `FACIAL_LOGIN_PASSWORD`，可自行修改为至少 12 字符的密码 |

OSS 需要私有、从未启用版本控制的 Bucket，配置角色可读写自己的对象前缀并可查询 Bucket 版本状态。不要复用主项目的对象前缀。代码沿用原项目对象存储校验。

向量模型配置与原索引必须完全一致；首次导入会复制现有 `HUAMEI_EMBEDDING_*` 参数。索引变更时更新配置，不允许仅因维度相同而混用模型。

```bash
npm run check
```

该命令只报告缺失配置项，不打印密钥。配置齐全后仍需实际检查数据库、模型与 OSS 连通性。

## 启动与使用

```bash
npm run build
npm start
```

浏览器打开 **http://127.0.0.1:4280/**，使用本项目 `.env` 中的 `FACIAL_LOGIN_PASSWORD` 登录。

1. 上传 1–3 张静态 JPG/PNG，单张不超过 5 MB，短边至少 480 像素，最多 2000 万像素。
2. 可填写年龄及关注部位，确认有权使用照片并同意分析。
3. 点击“开始面部分析”，页面轮询任务状态，离开页面不会取消任务。
4. 在任务详情查看原图、标注图或返回原图、逐图情况、完整报告，并下载 Markdown 报告。

`Ctrl-C` 停止独立服务组。此命令不会停止主项目或 PostgreSQL。新项目默认端口为网页/API `4280`、Python `8767`，不会占用主项目面部服务的 `8766`。

前端开发时，在另一个终端运行 `npm run dev --workspace @facial/web`，访问 `http://127.0.0.1:4281/`；后端仍由 `npm start` 启动。后端修改后重新构建和启动。

任务并发为一批，单批内部保留两张照片并行。重启后正在分析的任务标记为中断，不自动重复调用模型；用户需要主动新建任务。报告加密保存，数据库不保存图片字节或短时签名 URL。原图与产物保存为私有 OSS 对象，临时模型预处理图当前与任务一起保留，未实现定时删除策略。

## Docker / Linux

共用 PostgreSQL 与 OSS 均为外部依赖，此 Compose 不新建数据库。

```bash
node scripts/docker-env.mjs
docker compose -f deploy/compose.yml up --build -d
```

生成器把本机 loopback 数据库地址转换为 `host.docker.internal`；Linux Compose 配置了 host-gateway。数据库必须允许对应容器访问，若同一 Docker 网络有数据库服务，应在 `.env` 使用该服务 DNS。模型和图片域名必须从容器可达。

配置分别注入 Node 和 Python：Python 无业务写账号、报告密钥或 OSS 写密钥；Node 无模型密钥。面部镜像固定 `linux/amd64`，沿用原项目 MediaPipe 支持范围。

默认只绑定本机端口。需要公网部署时，在前面配置 HTTPS 反向代理、设置 `FACIAL_COOKIE_SECURE=true`，并把实际站点 Origin 加入 `FACIAL_ALLOWED_ORIGINS`。

## 验证

```bash
npm test
npm run test:python
```

数据库集成测试需要环境变量 `FACIAL_TEST_ADMIN_URL`。测试在该 PostgreSQL 服务上新建随机命名的临时数据库，结束后删除；不在主项目业务库写入测试记录。

```bash
node --test tests/integration.test.mjs
```

集成测试用受控内存图片存储和模拟分析响应验证业务链路；Python 测试验证原分析、标注、状态、图片与签名协议，并覆盖新的向量模型请求协议。真实视觉模型、OSS 和实际照片分析需在配置齐全后单独联调。

目录：`apps/web` 为网页；`services/api` 为业务 API；`services/analyzer` 为分析服务；`packages/object-storage` 为复制的 OSS 适配器；`db` 为新项目建表脚本；`contracts` 为跨语言响应契约；`migration-source.json` 记录复制来源和原字节摘要。`migration-reference` 仅保存迁移参考，里面的旧启动方式不适用于本项目。

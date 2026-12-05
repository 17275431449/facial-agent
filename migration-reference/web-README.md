# 面部分析员工工作台

独立 React / Vite / TypeScript 前端，从 `facial-agent` 的 `006a0c7b8c340e57694b1234f73c37f5cd24952c` 工作台功能迁入。独立构建和部署，分析由独立 Python 服务执行；Node runtime 负责授权、任务、OSS 和结果持久化。

```sh
npm --prefix apps/facial-console ci
npm --prefix apps/facial-console run build
npm --prefix apps/facial-console test
FACIAL_CONSOLE_API_ORIGIN=http://127.0.0.1:4178 npm --prefix apps/facial-console run dev
```

开发端口为 4179，页面基路径为 `/facial/`。API origin 必须是能够路由 `/api/auth/refresh`、`/api/admin/facial-analysis` 与现有员工登录入口的同源代理。打开 `/facial/?conversation_id=<规范企微会话UUID>`，也可在页面输入会话编号。刷新凭据只使用 HttpOnly cookie，access token 仅保存在内存；浏览器不持久化照片、报告或登录信息。

页面只复用客户会话已有独立分析授权，不提供代客户同意选项。照片使用 multipart 原始二进制上传，预览用 Blob URL，所有任务和图片读取均携带当前企微会话编号，支持已核实的同团队抖音来源承接。正式入口接受 1–3 张静态 JPG/PNG，单张不超过 5 MiB、最小边 480 像素、最多 2000 万像素。图片结果明确区分原图和标注图；任务状态和业务成功均以 Node 回执为准。员工确认发送沿用企微工作台，本页不直接向客户发消息。

从仓库根构建独立镜像：

```sh
docker build -f deploy/facial-console/Dockerfile -t huamei-facial-console:local .
```

容器监听 8080，需显式设置 `FACIAL_LOGIN_URL` 为现有客户运营员工入口，SaaS 同域部署设为 `/advisor/?workspace=operations`。`deploy/nginx/saas.conf.template` 在客户运营 `/advisor/` 所在的 **customer realm** 域名下，把 `/facial/` 代理到独立 `facial-console:8080`，把 `/api/admin/facial-analysis/` 代理到 Node runtime；refresh 和登录继续走同域现有平台 API。该 server 的历史变量名为 `ADMIN_SITE_ADDRESS`，并不表示使用 platform realm。前端服务通过变量解析，在未部署可选服务时不会阻止旧 nginx 启动。

`FACIAL_API_UPSTREAM` 默认 `agent-runtime:4200`，`FACIAL_AUTH_UPSTREAM` 默认 `platform-api:4203`，用于直接访问独立容器时的代理。正式入口应复用上述同源路径，不假设不同域能够共享 HttpOnly cookie。登录域、IAM 允许的 Origin 和 refresh cookie 域/路径须与实际部署匹配。镜像不内嵌 Node 或 Python 服务，不提供演示登录或无鉴权旁路。

组件测试使用合成响应；`npm --prefix apps/facial-console run test:browser` 覆盖桌面和手机视口的真实二进制上传、原图与标注图区分、报告下载及权限变化清理。模型、真实 OSS 和企微投递需另行通过实际环境验收。

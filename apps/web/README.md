# 独立面部分析工作台

React / TypeScript / Vite / Ant Design / TanStack Query / Zustand。

复用原工作台照片校验、预览和报告显示逻辑，改为本项目独立登录与任务 API。支持照片上传、任务进度、历史任务、原图和标注图对照及报告下载。所有照片与报告通过已登录的同源 Node 接口读取。

`npm run dev --workspace @facial/web` 开启 4281 开发端口，代理本项目 4280 API；正常启动由 Node 提供编译后的静态页面。配置步骤见根 README。

# 独立面部分析服务

分析核心从原项目 `services/facial-agent` 复制，保留视觉观察、关键点定位、语义复核、绘图、多图结果与报告生成。

本项目的 `knowledge_store.SharedKnowledgeRepository` 直接通过只读 `facial_reader` 账号读取同一个 PostgreSQL 中的面部知识索引，不再调用主项目 orchestrator。查询向量使用导入的主项目模型、维度与指令配置。

Node 仍是任务与 OSS 写入真源，通过签名 `/internal/v2/analyze` 调用本服务。图片上传前校验接口为 `/internal/v1/validate-image`；模型预处理图和结果图回传新项目的 Node artifact 接口。浏览器不直接调用 Python。

统一启动、配置与验证见仓库根 README。不要使用迁移参考文件中的旧命令。

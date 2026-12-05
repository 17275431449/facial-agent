# 不可变导入证据

`020b32c6/knowledge_data.py.source`为上游knowledge_data.py的原始字节，不是运行模块。SHA-256为`229e8e6b3e053b90cf9b3ef4570f21e8c926f0c540a0850c10c871ed8f00b9f6`。仅显式knowledge_import命令可读取它，通过AST读取字面量、不执行源码。

原始20条切片的8个字段保持不变，4模块三档方案通过稳定关联存储。规范内容SHA-256为`1d49f49929e3515044d15a60bb5606f3d0793e6f836538f8d1425dc42c33ecad`。这些资料仍为演示资料，未完成临床/业务验收。

本目录不可加入运行镜像或挂载到在线进程；导入成功后内容真源为PostgreSQL，不存在文件回退。upstream-manifest.json仅记录适配前来源，不是适配后发布校验清单；列出的上游SQLite配置模块及个人Mac启动文件已在适配时移除。

业务代码更新006a0c7b的增量来源记录见[upstream-update-006a0c7b.json](upstream-update-006a0c7b.json)。该提交未改变知识原字节，因此原知识来源revision、固定数据库版本和001迁移均保持不变；业务代码版本与知识内容版本分别追踪。

## FAISS 来源与灰度测试服务器部署

2026-11-09 核对本地 `origin/facial-agent` 指向 `eb43329fbc7f9adf6f45e16047db5ec38a5b2ea5`。其 `facial_agent/knowledge.py` 在每次进程启动时向模型请求20条知识的向量，进行 L2 归一化后加入内存 `faiss.IndexFlatIP`；分支中没有持久化向量文件，源码也没有索引序列化或读取逻辑。因此没有可直接复制的 FAISS 数据库文件。此结论绑定已读取的 Git 提交，不代表已确认远端分支最新状态。

原分支配置使用 `qwen3-vl-embedding`、1024维；当前主系统默认使用 `qwen3.7-text-embedding`、1024维。维度相同不代表向量空间兼容，不能将旧模型向量直接写入当前模型索引，也不能将主聊天索引绑定为面部知识。原分支的 `knowledge_data.py` 与本目录现有原件逐字节一致，SHA-256仍为 `229e8e6b3e053b90cf9b3ef4570f21e8c926f0c540a0850c10c871ed8f00b9f6`，20条文本和4模块方案无需再复制。

按本次用户安排，无法直接迁移的向量留待人工重新向量化，不由测试部署自动调用模型、排队构建或创建虚假就绪绑定。先以[提供方说明](../README.md#共用数据库与知识)中的 `knowledge_import` 命令验证原件；人工执行显式导入、构建及 ready 核验后，再按真实机构和当前 revision 绑定 `facial_analysis` 索引。此流程继续保留 demo/release 用途与批准边界；测试部署本身不将现有演示资料变为正式发布。

`eb43329f` 另增加14条标记为 `deepseek_generated` 的成因补充，源文件为 `facial_agent/assets/cause_supplements.json`，SHA-256为 `4089cae9f5c11913ed94c938ec4395c6c025e9d6c4d4cdb787d7b6ab9ded4868`。源分支明确不将这些补充作为向量召回证据。本轮仅记录差异，不接入当前分析链路、不作为原始企业资料导入；后续若接入需保留其生成来源和版本化数据库存储。

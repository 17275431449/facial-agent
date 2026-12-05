from .knowledge import KnowledgeIndex

class ToolError(RuntimeError):
    pass

def visual_analyze_tool(image_bytes_list: list[bytes], analyzer, *, debug: dict, message: str = '', focus_areas: list[str] | None = None) -> dict:
    try:
        return analyzer.analyze(image_bytes_list, debug=debug, message=message, focus_areas=focus_areas or [])
    except Exception as exc:
        raise ToolError(f"图片解析失败：{exc}") from exc

def knowledge_retrieve_tool(query_items: list[dict], index: KnowledgeIndex, *, trace: list) -> list[dict | None]:
    try:
        return index.retrieve(query_items, trace=trace)
    except Exception as exc:
        raise ToolError(f"知识检索失败：{exc}") from exc

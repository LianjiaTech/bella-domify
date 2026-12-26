import json
import os
import re
from typing import Any

import requests

from doc_parser.dom_parser.parsers.base import BaseConverter
from services.constants import OPENAI_API_KEY, OPENAPI_HOST
from utils.openapi_util import report_usage_log
from utils.service_client_util import get_service_client_headers


class FallbackConverter(BaseConverter):
    def __init__(self, stream: bytes, file_id: str, file_name: str, model: str = None,
                 timeout: int = 900, file_url: str = None, api_url: str = None,
                 ak_code: str = None, ak_sha: str = None, user: str = None,
                 trace_id: str = None):
        self.stream = stream
        self.file_id = file_id
        self.file_name = file_name
        self.model = model
        self.timeout = timeout
        self.file_url = file_url
        self.api_url = api_url or self._default_api_url()
        self.ak_code = ak_code
        self.ak_sha = ak_sha
        self.user = user
        self.trace_id = trace_id

    def dom_tree_parse(self, start: int = 0, end: int = None, pages: list = None, **kwargs):
        if not self.model:
            raise RuntimeError("fallback model is not configured")
        payload = {
            "model": self.model,
            "input": [{
                "role": "user",
                "content": [
                    {"type": "input_text", "text": self._prompt()},
                    self._file_item(),
                ],
            }],
            "temperature": 0,
            "max_output_tokens": 16000,
        }
        # 待核对：直连模式未必支持分账能力
        headers = get_service_client_headers(self.ak_code) or {
            "Authorization": f"Bearer {OPENAI_API_KEY}"
        }
        if self.trace_id:
            headers["X-BELLA-TRACE-ID"] = self.trace_id
        response = requests.post(
            self.api_url,
            json=payload,
            headers=headers,
            timeout=self.timeout,
        )
        response.raise_for_status()
        response_data = response.json()
        usage = response_data.get("usage")
        if isinstance(usage, dict):
            report_usage_log(
                user=self.user or "",
                model=self.model,
                usage=usage,
                ak_code=self.ak_code,
                ak_sha=self.ak_sha,
                bella_trace_id=self.trace_id,
                endpoint="/v1/responses",
            )
        content = self._response_text(response_data)
        result = self._parse_response(content)
        return self._to_domtree(result), self._to_markdown(result)

    @staticmethod
    def _default_api_url() -> str:
        host = (OPENAPI_HOST or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        return f"{host}/responses" if host.endswith("/v1") else f"{host}/v1/responses"

    def _file_item(self) -> dict:
        if not self.file_url:
            raise RuntimeError("fallback requires a publicly accessible file URL")
        return {"type": "input_file", "file_url": self.file_url}

    @staticmethod
    def _response_text(response_data: dict) -> str:
        if response_data.get("output_text"):
            return response_data["output_text"]
        for item in response_data.get("output", []):
            for content in item.get("content", []):
                if content.get("type") in {"output_text", "text"} and content.get("text"):
                    return content["text"]
        return ""

    def _prompt(self) -> str:
        return (
            "请将附件解析为文档 DOM 树，并只输出严格 JSON。不要输出 Markdown 或解释文字。"
            "顶层格式为 {\"summary\":\"\",\"pages\":[{\"page\":1,\"elements\":[...]}]}。"
            "每个元素格式为 {\"type\":\"Catalog|Title|ListItem|Formula|Code|Text|Figure|Table\","
            "\"text\":\"\",\"bbox\":[x0,y0,x1,y1],\"children\":[...]}。"
            "Figure 可增加 name、description；Table 必须增加 rows，每行是 {\"cells\":[{\"text\":\"...\"}]}。"
            "保留原文、阅读顺序、层级关系、表格行列和图形说明；无法判断类型时使用 Text。"
        )

    @staticmethod
    def _parse_response(content: Any) -> dict:
        if not isinstance(content, str) or not content.strip():
            raise ValueError("fallback model returned empty content")
        fenced = re.search(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL | re.IGNORECASE)
        payload = fenced.group(1) if fenced else content.strip()
        try:
            result = json.loads(payload)
        except json.JSONDecodeError as error:
            raise ValueError("fallback model returned invalid JSON") from error
        if not isinstance(result, dict) or not isinstance(result.get("pages"), list):
            raise ValueError("fallback model returned invalid pages structure")
        return result

    @staticmethod
    def _to_domtree(result: dict) -> dict:
        children = []
        for page in result["pages"]:
            if not isinstance(page, dict):
                continue
            children.extend(
                FallbackConverter._convert_elements(page.get("elements", []), page.get("page", 1))
            )
        return {"root": {"child": children}}

    @staticmethod
    def _convert_elements(elements: list, page_number: int) -> list:
        converted = []
        for element in elements:
            if not isinstance(element, dict):
                continue
            element_type = str(element.get("type", "Text")).strip().lower()
            element_type = {
                "catalog": "Catalog", "title": "Title", "listitem": "ListItem",
                "list": "ListItem", "formula": "Formula", "code": "Code",
                "text": "Text", "figure": "Figure", "table": "Table",
            }.get(element_type, "Text")
            layout_type = element_type if element_type in {
                "Catalog", "Title", "ListItem", "Formula", "Code", "Text", "Figure", "Table"
            } else "Text"
            text = str(element.get("text", ""))
            rows = []
            for row in element.get("rows", []) if layout_type == "Table" else []:
                if not isinstance(row, dict):
                    continue
                cells = []
                for cell in row.get("cells", []):
                    if isinstance(cell, dict):
                        cells.append({"text": str(cell.get("text", "")), "start_row": 0,
                                      "end_row": 0, "start_col": len(cells), "end_col": len(cells)})
                rows.append({"cells": cells})
            raw_element = {
                "layout_type": layout_type,
                "text": text,
                "bbox": FallbackConverter._bbox(element.get("bbox")),
                "page_num": [page_number],
                "rows": rows,
                "image_ocr_result": text if layout_type == "Figure" else "",
                "image_link": "",
            }
            if layout_type == "Figure":
                raw_element["figure_name"] = str(element.get("name", ""))
                raw_element["figure_description"] = str(element.get("description", ""))
            converted.append({
                "child": FallbackConverter._convert_elements(element.get("children", []), page_number),
                "element": raw_element,
            })
        return converted

    @staticmethod
    def _bbox(value: Any) -> list:
        if isinstance(value, list) and len(value) == 4:
            try:
                return [float(item) for item in value]
            except (TypeError, ValueError):
                pass
        return [0.0, 0.0, 0.0, 0.0]

    @staticmethod
    def _to_markdown(result: dict) -> str:
        return "\n\n".join(
            str(element["text"])
            for page in result["pages"] if isinstance(page, dict)
            for element in FallbackConverter._walk_elements(page.get("elements", []))
            if element.get("text")
        )

    @staticmethod
    def _walk_elements(elements: list):
        for element in elements:
            if not isinstance(element, dict):
                continue
            yield element
            yield from FallbackConverter._walk_elements(element.get("children", []))

from functools import cache
from typing import List

import httpx
from bella_openapi.config import openapi_config

from doc_parser.dom_parser.provider.vision_model_provider import VisionModelProvider
from services.constants import HTTP_TIMEOUT_SECONDS


class OpenAIVisionModelProvider(VisionModelProvider):

    @cache
    def get_model_list(self) -> List[str]:
        """
        获取OpenAI Vision模型列表

        Returns:
            List[str]: OpenAI Vision模型列表
        """
        host = openapi_config.OPENAPI_HOST
        console_key = openapi_config.OPENAPI_CONSOLE_KEY
        if not host or not console_key:
            raise RuntimeError(
                "视觉模型列表接口配置缺失: "
                f"OPENAPI_HOST={'已配置' if host else '未配置'}, "
                f"OPENAPI_CONSOLE_KEY={'已配置' if console_key else '未配置'}"
            )
        response = httpx.get(
            host + '/console/model/list',
            headers={'Authorization': console_key, 'Content-Type': 'application/json'},
            params={'status': 'active', 'features': 'vision'},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        data = payload.get('data') if isinstance(payload, dict) else None
        code = payload.get('code') if isinstance(payload, dict) else None
        if code not in (None, 200) or not isinstance(data, list):
            raise RuntimeError(
                f"模型列表接口返回无效数据: code={code}, data类型={type(data).__name__}, response={payload}; "
                "请检查 OPENAPI_HOST、OPENAPI_CONSOLE_KEY 及控制台访问权限"
            )
        return [model['modelName'] for model in data]

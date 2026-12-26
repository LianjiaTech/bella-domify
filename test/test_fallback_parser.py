import pytest

from doc_parser.dom_parser.parsers.fallback.converter import FallbackConverter
from server.protocol.standard_domtree import StandardDomTree


def test_fallback_response_converts_to_domtree_and_markdown():
    result = {
        "pages": [{
            "page": 2,
            "elements": [
                {"type": "title", "text": "标题"},
                {"type": "table", "text": "表格", "rows": [
                    {"cells": [{"text": "A"}, {"text": "B"}]}
                ]},
            ],
        }]
    }

    domtree = FallbackConverter._to_domtree(result)
    markdown = FallbackConverter._to_markdown(result)

    assert domtree["root"]["child"][0]["element"]["layout_type"] == "Title"
    assert domtree["root"]["child"][0]["element"]["page_num"] == [2]
    assert domtree["root"]["child"][1]["element"]["layout_type"] == "Table"
    assert domtree["root"]["child"][1]["element"]["rows"][0]["cells"][1]["text"] == "B"
    assert markdown == "标题\n\n表格"
    standard = StandardDomTree.from_domtree_dict(
        domtree=domtree,
        file_info={"id": "file-1", "filename": "demo.pdf"},
    )
    assert standard.root.children[0].element.type == "Title"
    assert standard.root.children[1].element.type == "Table"


def test_fallback_response_accepts_json_fence():
    result = FallbackConverter._parse_response('```json\n{"pages": []}\n```')

    assert result == {"pages": []}


def test_fallback_file_item_prefers_public_url():
    converter = FallbackConverter(b"content", "file-1", "demo.pdf", file_url="https://example.com/demo.pdf")

    assert converter._file_item() == {
        "type": "input_file",
        "file_url": "https://example.com/demo.pdf",
    }


def test_fallback_file_item_requires_public_url():
    converter = FallbackConverter(b"content", "file-1", "demo.pdf")

    with pytest.raises(RuntimeError, match="publicly accessible file URL"):
        converter._file_item()


def test_fallback_calls_responses_api(monkeypatch):
    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        @staticmethod
        def json():
            return {"output_text": '{"pages": []}'}

    def fake_post(url, json, headers, timeout):
        captured.update({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return FakeResponse()

    monkeypatch.setattr(
        "doc_parser.dom_parser.parsers.fallback.converter.requests.post", fake_post
    )
    monkeypatch.setattr(
        "doc_parser.dom_parser.parsers.fallback.converter.get_service_client_headers",
        lambda ak_code: {
            "Authorization": "Bearer service-token",
            "X-Service-Client": "document-parser",
            "X-Effective-Api-Key-Code": ak_code,
        },
    )
    converter = FallbackConverter(
        b"content", "file-1", "demo.pdf", model="test-model",
        api_url="https://example.com/v1/responses", file_url="https://example.com/demo.pdf",
        ak_code="ak-user-1", ak_sha="sha-user-1", user="user-1", trace_id="trace-1",
    )

    converter.dom_tree_parse()

    assert captured["url"].endswith("/v1/responses")
    assert captured["headers"]["Authorization"] == "Bearer service-token"
    assert captured["headers"]["X-Service-Client"] == "document-parser"
    assert captured["headers"]["X-Effective-Api-Key-Code"] == "ak-user-1"
    assert captured["headers"]["X-BELLA-TRACE-ID"] == "trace-1"
    assert captured["json"]["input"][0]["content"][1] == {
        "type": "input_file", "file_url": "https://example.com/demo.pdf"
    }

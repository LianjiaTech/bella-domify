class FallbackParserNotImplemented(RuntimeError):
    pass


def parse_fallback(file_info: dict, contents: bytes, callbacks: list) -> None:
    raise FallbackParserNotImplemented(
        f"降级解析器尚未实现 file_id={file_info.get('id')}"
    )

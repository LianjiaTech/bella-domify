# -*- coding: utf-8 -*-
"""
文件校验相关的公共函数
"""
from doc_parser.context import logger_context
from server.common.exception import BusinessError
from io import BytesIO
import openpyxl
import xlrd

logger = logger_context.get_logger()


def check_file_size(file_info: dict, max_size_mb: int = 100) -> float:
    """
    检查文件大小，返回文件大小(MB)
    
    Args:
        file_info: 文件信息字典，包含 id, bytes, filename 等字段
        max_size_mb: 最大文件大小限制(MB)，默认100MB
        
    Returns:
        float: 文件大小(MB)
        
    Raises:
        BusinessError: 当文件大小超出限制时
    """
    file_id = file_info["id"]
    file_size = file_info["bytes"]
    file_name = file_info["filename"]
    file_size_m = file_size / (1000 * 1000)

    if file_size_m > max_size_mb:
        logger.error(f"文件大小超出限制. file_id:{file_id} file_name:{file_name} file_size:{file_size_m}M")
        raise BusinessError(f"文件大小超出限制({max_size_mb}MB)，处理中止")
    
    return file_size_m


def check_excel_safety(contents: bytes, file_name: str = "", max_rows: int = 10_000) -> None:
    """Reject Excel files with worksheets exceeding the row limit."""
    try:
        if file_name.lower().endswith(".xls"):
            workbook = xlrd.open_workbook(file_contents=contents, on_demand=True)
            worksheets = ((sheet.name, sheet.nrows) for sheet in workbook.sheets())
        else:
            workbook = openpyxl.load_workbook(BytesIO(contents), read_only=True, data_only=True)
            worksheets = ((sheet.title, sheet.max_row or 0) for sheet in workbook.worksheets)
        for sheet_name, row_count in worksheets:
            if row_count > max_rows:
                raise BusinessError(f"Excel工作表[{sheet_name}]行数过大({row_count})，处理中止")
    except BusinessError:
        raise
    except Exception as error:
        raise BusinessError(f"Excel文件校验失败: {error}") from error
    finally:
        if 'workbook' in locals() and hasattr(workbook, "close"):
            workbook.close()

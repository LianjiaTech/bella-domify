# -*- coding: utf-8 -*-
# ===============================================================
#
#    Copyright (C) 2024 Beike, Inc. All Rights Reserved.
#
#    @Create Author : luxu
#    @Create Time   : 2024/11/05
#    @Description   :
#
# ===============================================================
import io
import json
import multiprocessing
import time
import uuid
from multiprocessing import Manager

import requests
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from doc_parser.context import logger_context, parser_context
from doc_parser.dom_parser.parsers.excel.converter import XlsxExcelConverter, XlsExcelConverter
from doc_parser.dom_parser.parsers.pdf.converter import PDFConverter
from doc_parser.dom_parser.parsers.txt.converter import TxtConverter
from doc_parser.layout_parser import pdf_parser, xlsx_parser, csv_parser, pic_parser
from doc_parser.layout_parser import pptx_parser, txt_parser, xls_parser, docx_parser
from server.protocol.standard_domtree import StandardDomTree
from services.constants import OPENAI_API_KEY, OPENAPI_HOST
from services.constants import FILE_DOWNLOAD_TIMEOUT_SECONDS, HTTP_TIMEOUT_SECONDS, ParseType
from settings.ini_config import config
from utils import general_util
from utils.docx2pdf_util import convert_docx_to_pdf
from utils.service_client_util import get_service_client_headers
from server.common.file_validation import check_excel_safety
import urllib.parse

logger = logger_context.get_logger()

# 开始解析
DOCUMENT_PARSE_BEGIN = "document_parse_begin"
# domtree解析完毕
DOCUMENT_PARSE_DOMTREE_FINISH = "document_parse_domtree_finish"
# 全部解析完毕
DOCUMENT_PARSE_FINISH = "document_parse_finish"
# 解析失败
DOCUMENT_PARSE_FAIL = "document_parse_fail"

# DOCX转PDF任务状态
DOCX_TO_PDF_BEGIN = "docx_to_pdf_begin"
DOCX_TO_PDF_FINISH = "docx_to_pdf_finish"
DOCX_TO_PDF_FAIL = "docx_to_pdf_fail"

FILE_API_URL = config.get('FILEAPI', 'URL')
PARSE_TIMEOUT_SECONDS = 110
PARSE_MODE = config.get('PARSER', 'mode', fallback='domtree').strip().lower()
if PARSE_MODE not in {'layout', 'domtree'}:
    raise ValueError("PARSER.mode must be 'layout' or 'domtree'")
logger.info("解析模式已加载 mode=%s", PARSE_MODE)

percent_map = {
    DOCUMENT_PARSE_BEGIN: 0,
    DOCUMENT_PARSE_DOMTREE_FINISH: 50,
    DOCUMENT_PARSE_FINISH: 100,
    DOCUMENT_PARSE_FAIL: 100,
    DOCX_TO_PDF_BEGIN: 0,
    DOCX_TO_PDF_FINISH: 100,
    DOCX_TO_PDF_FAIL: 100,
}


def validate_parameters(file_name, file):
    # 参数检验
    if not file_name:
        raise ValueError("异常：参数为空 file_name")
    if not file:
        raise ValueError("异常：参数为空 file")
    if '.' not in file_name:
        raise ValueError("异常：文件名没有包含后缀")


def layout_parse(file_name: str = None, file: bytes = None, task_id=""):
    file_extension = general_util.get_file_type(file_name)
    parsers = {'pptx': pptx_parser, 'pdf': pdf_parser, 'docx': docx_parser,
               'csv': csv_parser, 'xlsx': xlsx_parser, 'xls': xls_parser,
               'txt': txt_parser, 'md': txt_parser, 'json': txt_parser,
               'jsonl': txt_parser, 'py': txt_parser, 'c': txt_parser,
               'cpp': txt_parser, 'java': txt_parser, 'js': txt_parser,
               'sh': txt_parser, 'xml': txt_parser, 'yaml': txt_parser,
               'html': txt_parser, 'png': pic_parser, 'jpeg': pic_parser,
               'jpg': pic_parser, 'bmp': pic_parser}
    parser = parsers.get(file_extension)
    if parser is None:
        raise ValueError("异常：不支持的文件类型")
    result_json, result_text = parser.layout_parse(file)
    if result_json is None:
        result_json = {}
    if result_text is None:
        result_text = ""
    if task_id and parser_context.parse_result_cache_provider:
        parser_context.parse_result_cache_provider.upload_parse_result(task_id, result_json, ParseType.LAYOUT.value)
    return result_json, result_text



def domtree_parse(file_name: str = None, file: bytes = None, task_id=""):
    # 获取缓存
    if parser_context.parse_result_cache_provider:
        cache_result_domtree = parser_context.parse_result_cache_provider.get_parse_result(task_id,
                                                                                           ParseType.DOMTREE.value)
        cache_result_markdown = parser_context.parse_result_cache_provider.get_parse_result(task_id,
                                                                                            ParseType.MARKDOWN.value)
        if cache_result_domtree and cache_result_markdown:
            logger.info(f'缓存获取成功 file_id：{task_id}')
            return True, cache_result_domtree, cache_result_markdown

    # json转换
    def convert_to_json(obj):
        json_compatible_data = jsonable_encoder(obj)
        json_string = json.dumps(json_compatible_data, ensure_ascii=False, indent=2)
        return json_string, json_compatible_data

    # 参数检验
    validate_parameters(file_name, file)
    # 获取文件后缀
    file_extension = general_util.get_file_type(file_name)
    logger.info(f'domtree_parse解析开始 文件名：{file_name}')

    # 根据后缀判断文件类型
    if file_extension == 'pdf':
        try:
            dom_tree_model, markdown_res = pdf_parse(file)
            _, json_compatible_data = convert_to_json(dom_tree_model)
            logger.info(f'domtree_parse解析完毕 文件名：{file_name}')

            if task_id and parser_context.parse_result_cache_provider:
                parser_context.parse_result_cache_provider.upload_parse_result(task_id, json_compatible_data,
                                                                               ParseType.DOMTREE.value)
                parser_context.parse_result_cache_provider.upload_parse_result(task_id, markdown_res,
                                                                               ParseType.MARKDOWN.value)

            return True, json_compatible_data, markdown_res
        except Exception as e:
            logger.error('domtree_parse解析失败。[文件类型]pdf [原因]未知 [Exception]:%s', e)
            raise
    elif file_extension == 'csv' or file_extension == 'txt' or file_extension == 'md' or file_extension == 'html':
        converter = TxtConverter(stream=file)
        txt_dom_tree = converter.dom_tree_parse()
        _, json_compatible_data = convert_to_json(txt_dom_tree)
        txt_markdown = txt_dom_tree.to_markdown()
        if task_id and parser_context.parse_result_cache_provider:
            parser_context.parse_result_cache_provider.upload_parse_result(task_id, json_compatible_data,
                                                                           ParseType.DOMTREE.value)
            parser_context.parse_result_cache_provider.upload_parse_result(task_id, txt_markdown,
                                                                           ParseType.MARKDOWN.value)
        return True, json_compatible_data, txt_markdown
    elif file_extension == 'xlsx':
        converter = XlsxExcelConverter(stream=file)
        xlsx_dom_tree = converter.dom_tree_parse()
        _, json_compatible_data = convert_to_json(xlsx_dom_tree)
        xlsx_markdown = xlsx_dom_tree.to_markdown()
        if task_id and parser_context.parse_result_cache_provider:
            parser_context.parse_result_cache_provider.upload_parse_result(task_id, json_compatible_data,
                                                                           ParseType.DOMTREE.value)
            parser_context.parse_result_cache_provider.upload_parse_result(task_id, xlsx_markdown,
                                                                           ParseType.MARKDOWN.value)
        return True, json_compatible_data, xlsx_markdown
    elif file_extension == 'xls':
        converter = XlsExcelConverter(stream=file)
        xls_dom_tree = converter.dom_tree_parse()
        _, json_compatible_data = convert_to_json(xls_dom_tree)
        xls_markdown = xls_dom_tree.to_markdown()
        if task_id and parser_context.parse_result_cache_provider:
            parser_context.parse_result_cache_provider.upload_parse_result(task_id, json_compatible_data,
                                                                           ParseType.DOMTREE.value)
            parser_context.parse_result_cache_provider.upload_parse_result(task_id, xls_markdown,
                                                                           ParseType.MARKDOWN.value)
        return True, json_compatible_data, xls_markdown

    else:
        raise ValueError("异常：不支持的文件类型")


def worker(func, args, return_dict, key):
    # 子进程中重新注入 logger，确保 OCR 等子进程日志也写入文件
    from settings.logging import init_logger
    logger_context.register_logger(init_logger())
    # 在子进程中设置上下文变量的值
    try:
        return_dict[key] = {"ok": True, "result": func(*args)}
    except Exception as error:
        return_dict[key] = {
            "ok": False,
            "error": f"{type(error).__name__}: {error}",
        }


# layout解析
def layout_parse_and_callback(file_id, file_name: str, contents: bytes, callbacks: list, user_info: dict = None,
                              parser_context_param=None):
    try:
        parser_context.register_all(parser_context_param)
        # 在子进程中重新设置用户信息
        user_info = user_info or {}
        if user_info.get('user'):
            parser_context.register_user(user_info['user'])
        parser_context.register_ak_code(user_info.get('ak_code'))
        parser_context.register_ak_sha(user_info.get('ak_sha'))
        logger_context.get_logger().info(
            f"子进程验证 - ak_code: {parser_context.get_ak_code()}, ak_sha: {parser_context.get_ak_sha()}, user: {parser_context.get_user()}")
        # 获取版面解析结果
        layout_result_json, layout_result_text = layout_parse(file_name, contents, file_id)
        # 解析失败，直接回调
        if not layout_result_json:
            logger.warning(f'layout解析失败 file_id {file_id}')
            return layout_result_text, layout_result_json

        if parser_context.parse_result_cache_provider:
            parser_context.parse_result_cache_provider.upload_parse_result(file_id, layout_result_json,
                                                                           ParseType.LAYOUT.value)

        # 解析完毕回调
        callback_parse_progress(file_id, DOCUMENT_PARSE_LAYOUT_FINISH, callbacks)
    except Exception as e:
        logger.info(f"Exception layout_parse_and_callback: {e}")
        raise
    return layout_result_text, layout_result_json


# domtree解析
def domtree_parse_and_callback(file_id, file_name: str, contents: bytes, callbacks: list, user_info: dict = None,
                               parser_context_param=None):
    try:
        parser_context.register_all(parser_context_param)
        # 在子进程中重新设置用户信息
        user_info = user_info or {}
        if user_info.get('user'):
            parser_context.register_user(user_info['user'])
        parser_context.register_ak_code(user_info.get('ak_code'))
        parser_context.register_ak_sha(user_info.get('ak_sha'))
        logger_context.get_logger().info(f"domtree子进程开始: file_id={file_id}")
        logger_context.get_logger().info(
            f"子进程验证 - ak_code: {parser_context.get_ak_code()}, ak_sha: {parser_context.get_ak_sha()}, user: {parser_context.get_user()}")
        # 获取domtree解析结果
        parse_succeed, parse_result, markdown_res = domtree_parse(file_name, contents, file_id)
        # 解析失败，直接回调
        if not parse_succeed:
            logger.warning(f'domtree解析失败 file_id {file_id}')
            return {}

        if not parse_result and not markdown_res:
            # 无解析结果，不上报
            return {}

        # 解析结果
        if parser_context.parse_result_cache_provider:
            parser_context.parse_result_cache_provider.upload_parse_result(file_id, parse_result,
                                                                           ParseType.DOMTREE.value)
            parser_context.parse_result_cache_provider.upload_parse_result(file_id, markdown_res,
                                                                           ParseType.MARKDOWN.value)

        # 解析完毕回调
        callback_parse_progress(file_id, DOCUMENT_PARSE_DOMTREE_FINISH, callbacks)
    except Exception as e:
        logger.info(f"Exception domtree_parse_and_callback: {e}")
        raise
    return parse_result, markdown_res


# 从FileAPI获取文件
def file_api_retrieve_file(file_id):
    url = f"{FILE_API_URL}/v1/files/{file_id}/content"
    headers = {"Authorization": f"Bearer {OPENAI_API_KEY}"}
    response = requests.get(url, headers=headers, timeout=FILE_DOWNLOAD_TIMEOUT_SECONDS)
    return response.content


# 从FileAPI获取文件名称
def file_api_get_file_info(file_id):
    url = f"{FILE_API_URL}/v1/files/{file_id}"
    headers = {"Authorization": f"Bearer {OPENAI_API_KEY}"}
    response = requests.get(url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
    response_data = json.loads(response.content)
    return response_data


def file_api_get_file_url(file_id, expires=86400):
    url = f"{FILE_API_URL}/v1/files/{file_id}/url"
    headers = {"Authorization": f"Bearer {OPENAI_API_KEY}"}
    response = requests.get(url, headers=headers, params={"expires": expires}, timeout=30)
    response.raise_for_status()
    response_data = response.json()
    file_url = response_data.get("url") if isinstance(response_data, dict) else None
    if not file_url:
        raise RuntimeError(f"file API returned no public URL for {file_id}")
    return file_url


def file_api_upload_domtree(io, file_id, file_meta: dict = None):
    """
    向 file_api 上传文件的 dom-tree

    Args:
        io: 文件内容（二进制）
        file_id: 文件ID
        file_meta: 包含 ak_code、space_code、cuid、cu_name 的文件元数据信息。
            ak_code 来自 Kafka 消息；未传 file_meta 时使用当前任务上下文。

    Returns:
        响应数据
    """
    url = f"{FILE_API_URL}/v1/files/dom-tree"
    ak_code = file_meta.get('ak_code') if file_meta is not None else parser_context.get_ak_code()
    service_client_headers = get_service_client_headers(ak_code)
    headers = service_client_headers or {"Authorization": f"Bearer {OPENAI_API_KEY}"}

    if file_meta:
        user_headers = {
            'X-BELLA-SPACE-CODE': str(file_meta.get('space_code', '')),
            'X-BELLA-OPERATOR-ID': str(file_meta.get('cuid', '')),
            'X-BELLA-OPERATOR-NAME': urllib.parse.quote(str(file_meta.get('cu_name', ''))),
        }
        headers.update({k: v for k, v in user_headers.items() if v})

    # 生成基于UUID的domtree文件名
    domtree_uuid = str(uuid.uuid4())
    domtree_filename = f"dom_tree_{domtree_uuid}.json"

    # 发送请求
    response = requests.post(
        url,
        files={
            "file": (domtree_filename, io, "application/json")
        },
        data={"file_id": file_id},
        headers=headers,
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    response.raise_for_status()

    # 解析响应
    try:
        response_data = json.loads(response.content)
        return response_data
    except json.JSONDecodeError:
        return {"error": {"message": response.content, "type": "Failed to decode response"}}


def file_api_upload_pdf(pdf_stream: io.BytesIO, file_id: str, file_meta: dict = None) -> dict:
    """
    向 file_api 上传 PDF 文件

    Args:
        pdf_stream: PDF 文件流
        file_id: 文件ID
        file_meta: 包含space_code、cuid、cu_name的文件元数据信息

    Returns:
        响应数据
    """
    url = f"{FILE_API_URL}/v1/files/pdf"
    headers = {"Authorization": f"Bearer {OPENAI_API_KEY}"}

    if file_meta:
        user_headers = {
            'X-BELLA-SPACE-CODE': str(file_meta.get('space_code', '')),
            'X-BELLA-OPERATOR-ID': str(file_meta.get('cuid', '')),
            'X-BELLA-OPERATOR-NAME': urllib.parse.quote(str(file_meta.get('cu_name', '')))
        }
        headers.update({k: v for k, v in user_headers.items() if v})

    # 重置流位置到开始
    pdf_stream.seek(0)

    # 生成基于UUID的PDF文件名
    pdf_uuid = str(uuid.uuid4())
    pdf_filename = f"pdf_{pdf_uuid}.pdf"

    # 发送请求
    response = requests.post(
        url,
        files={
            "file": (pdf_filename, pdf_stream, "application/pdf")
        },
        data={"file_id": file_id},
        headers=headers,
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    response.raise_for_status()

    # 解析响应
    try:
        response_data = json.loads(response.content)
        return response_data
    except json.JSONDecodeError:
        return {"error": {"message": response.content, "type": "Failed to decode response"}}


def parse_result_layout_and_domtree(file_info, callbacks: list):
    file_id = file_info["id"]
    try:
        result = _parse_file(file_info, callbacks)
    except Exception as error:
        _report_failed_task(file_id, DOCUMENT_PARSE_FAIL, callbacks, str(error))
        raise

    succeeded = result and (result.get("domtree_result") or result.get("markdown_result"))
    status = DOCUMENT_PARSE_FINISH if succeeded else DOCUMENT_PARSE_FAIL
    _require_terminal_progress(file_id, status, callbacks)
    return result


def _parse_file(file_info, callbacks):
    file_id = file_info["id"]
    file_name = file_info["filename"]
    file_meta = file_info.get("file_meta", {})

    # 设置ak_code到context
    ak_code = file_meta.get("ak_code", "")
    parser_context.register_ak_code(ak_code)

    # 设置ak_sha到context
    ak_sha = file_meta.get("ak_sha", "")
    parser_context.register_ak_sha(ak_sha)

    logger.info(f"parse_result_layout_and_domtree 开始解析 file_id:{file_id}")
    start_time = time.time()

    callback_parse_progress(file_id, DOCUMENT_PARSE_BEGIN, callbacks)
    # 读取文件流内容
    contents = file_api_retrieve_file(file_id)

    # 检查是否需要转换
    file_extension = general_util.get_file_type(file_name)
    pdf_stream = None

    if file_extension in ['doc', 'docx']:
        # 直接调用 DOCX2PDF 任务来处理转换和上报
        convert_result = convert_docx_to_pdf_task(file_info, callbacks)
        if not convert_result:
            return None

        # 转换成功，更新文件名并使用返回的PDF流
        file_name = convert_result["pdf_file_name"]
        pdf_stream = convert_result["pdf_stream"]

    parse_contents = pdf_stream if pdf_stream else contents
    if general_util.get_file_type(file_name) in {"xls", "xlsx"}:
        check_excel_safety(parse_contents, file_name)
    user_info = {
        'user': parser_context.get_user(),
        'ak_code': parser_context.get_ak_code(),
        'ak_sha': parser_context.get_ak_sha()
    }
    parse_result_raw = _parse_in_parallel(file_id, file_name, parse_contents, callbacks, user_info)
    layout_raw = parse_result_raw.get("layout_parse")
    layout_result = layout_raw[1] if isinstance(layout_raw, (tuple, list)) and len(layout_raw) > 1 else None
    logger.info("解析结果 file_id=%s mode=%s layout_present=%s", file_id, PARSE_MODE, layout_result is not None)
    domtree_result = parse_result_raw["domtree_parse"][0] if parse_result_raw["domtree_parse"] else None
    markdown_result = parse_result_raw["domtree_parse"][1] if parse_result_raw["domtree_parse"] else None

    # 解析结果缓存
    if parser_context.parse_result_cache_provider:
        parser_context.parse_result_cache_provider.upload_parse_result(file_id, layout_result, ParseType.LAYOUT.value)
        parser_context.parse_result_cache_provider.upload_parse_result(file_id, domtree_result, ParseType.DOMTREE.value)
        parser_context.parse_result_cache_provider.upload_parse_result(file_id, markdown_result,
                                                                       ParseType.MARKDOWN.value)

    # 解析结果先上传，再发送最终状态。
    if domtree_result:
        standard_dom_tree = StandardDomTree.from_domtree_dict(domtree=domtree_result, file_info=file_info)
        standard_dom_tree_json = jsonable_encoder(standard_dom_tree.root)
        uploaded = file_api_upload_domtree(
            file_id=file_id,
            io=io.StringIO(json.dumps(standard_dom_tree_json, ensure_ascii=True)),
            file_meta=file_meta,
        )
        if not isinstance(uploaded, dict) or not uploaded or "error" in uploaded:
            raise RuntimeError(f'DOM tree upload failed for {file_id}')
        logger.info(f"上传domtree到file_api成功 file_id:{file_id}")

    # 记录结束时间并计算总耗时
    end_time = time.time()
    total_time = end_time - start_time
    minutes = int(total_time // 60)
    seconds = int(total_time % 60)
    logger.info(f"parse_result_layout_and_domtree 完成解析 file_id:{file_id}, 总耗时: {minutes}分钟{seconds}秒")
    return {
        "layout_result": layout_result,
        "domtree_result": domtree_result,
        "markdown_result": markdown_result,
    }


def _parse_in_parallel(file_id, file_name, contents, callbacks, user_info):
    deadline = time.monotonic() + PARSE_TIMEOUT_SECONDS
    logger.info("解析子进程启动 file_id=%s timeout_seconds=%s", file_id, PARSE_TIMEOUT_SECONDS)
    with Manager() as manager:
        results = manager.dict()
        args = (file_id, file_name, contents, callbacks, user_info, parser_context)
        started = []
        try:
            parse_tasks = [('layout_parse', layout_parse_and_callback),
                           ('domtree_parse', domtree_parse_and_callback)] \
                if PARSE_MODE == 'layout' else [('domtree_parse', domtree_parse_and_callback)]
            for key, func in parse_tasks:
                process = multiprocessing.Process(target=worker, args=(func, args, results, key))
                process.start()
                started.append((key, process))

            for key, process in started:
                process.join(timeout=max(0, deadline - time.monotonic()))
                if process.is_alive():
                    raise TimeoutError(f'{key} 子进程超时 file_id={file_id}')
            parsed_results = dict(results)
            for key, result in parsed_results.items():
                if not result.get("ok"):
                    raise RuntimeError(f"{key} 解析失败: {result['error']}")
            for key, process in started:
                if key not in parsed_results:
                    raise RuntimeError(
                        f"{key} 子进程未返回解析结果 exitcode={process.exitcode} file_id={file_id}"
                    )
            return {key: result["result"] for key, result in parsed_results.items()}
        finally:
            for _, process in started:
                if process.is_alive():
                    logger.error("解析子进程超时，准备terminate file_id=%s pid=%s", file_id, process.pid)
                    process.terminate()
            for _, process in started:
                process.join(timeout=1)
                if process.is_alive():
                    logger.error("解析子进程terminate后仍存活，准备kill file_id=%s pid=%s", file_id, process.pid)
                    process.kill()
                    process.join(timeout=1)
                if not process.is_alive():
                    logger.error("解析子进程已回收 file_id=%s pid=%s exitcode=%s",
                                 file_id, process.pid, process.exitcode)
                    process.close()
                else:
                    logger.error("解析子进程未退出 file_id=%s pid=%s", file_id, process.pid)


# 同步解析接口(file_name)
def parse_doc(file_name, contents: bytes, parse_type, strategy: dict):
    # 对文件名和文件内容进行md5加密，task_id主要是为了cache
    task_id = general_util.unified_md5(file_name, contents, parse_type, strategy)

    # 检查是否需要转换
    file_extension = general_util.get_file_type(file_name)
    pdf_stream = None
    if file_extension in ['doc', 'docx']:
        pdf_stream, file_name = convert_docx_to_pdf(file_name, contents)

    parse_contents = pdf_stream if pdf_stream else contents

    parse_type_res = parse_type + "_result"
    # 定义解析函数映射
    parse_functions = {
        "layout_result": lambda file_name, contents: layout_parse(file_name, contents, task_id)[0],
        "domtree_result": lambda file_name, contents: domtree_parse(file_name, contents, task_id)[1],
        # 只返回domtree_parse_result
        "markdown_result": lambda file_name, contents: domtree_parse(file_name, contents, task_id)[2],
        # 只返回markdown_res
        "all_result": lambda file_name, contents: {
            "layout_result": layout_parse(file_name, contents, task_id)[0],
            "domtree_result": domtree_parse(file_name, contents, task_id)[1],
            "markdown_result": domtree_parse(file_name, contents, task_id)[2],
        }
    }

    # 检查parse_type是否有效
    if parse_type_res not in parse_functions:
        raise HTTPException(
            status_code=404,
            detail="parse_type传参异常，枚举值范围[domtree, layout, markdown, all]"
        )

    try:
        parse_result = parse_functions[parse_type_res](file_name, parse_contents)
    except HTTPException:
        raise
    except Exception as error:
        logger.exception("文档解析失败 file_name=%s parse_type=%s", file_name, parse_type)
        raise HTTPException(
            status_code=422,
            detail=f"文档解析失败：{error}",
        ) from error
    # 返回结果
    ret = parse_result if parse_type_res == "all_result" else {parse_type_res: parse_result}
    # 返回task_id
    ret["task_id"] = task_id
    return ret


class CallbackDeliveryError(RuntimeError):
    pass


def callback_parse_progress(file_id, status_code, callbacks, message=""):
    delivered = callback_file_api(file_id, status_code, message)
    for callback in callbacks:
        delivered = callback_other_api(file_id, status_code, callback, message) and delivered
    return delivered


def _require_terminal_progress(file_id, status_code, callbacks, message=""):
    if not callback_parse_progress(file_id, status_code, callbacks, message):
        raise CallbackDeliveryError(f'Failed to report {status_code} for {file_id}')


def _report_failed_task(file_id, status_code, callbacks, message=""):
    try:
        _require_terminal_progress(file_id, status_code, callbacks, message)
    except Exception as error:
        logger.error("失败状态上报未完成 file_id=%s status=%s error=%s",
                     file_id, status_code, type(error).__name__)


def callback_file_api(file_id, status_code, message: str = ""):
    # 根据状态码选择对应的处理器名称
    if status_code in [DOCX_TO_PDF_BEGIN, DOCX_TO_PDF_FINISH, DOCX_TO_PDF_FAIL]:
        postprocessor_name = "docx_to_pdf_converter"
    else:
        postprocessor_name = "document_parser"

    url = f"{FILE_API_URL}/v1/files/{file_id}/progress/{postprocessor_name}"
    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": "application/json"
    }
    data = {
        "file_id": file_id,
        "status": status_code,
        "message": message,
        "percent": percent_map.get(status_code, 0)
    }
    try:
        response = requests.post(url, headers=headers, json=data, timeout=HTTP_TIMEOUT_SECONDS)
        response.raise_for_status()
        if not 200 <= response.status_code < 300:
            logger.warning("File API回调返回非成功状态 file_id=%s status=%s http_status=%s",
                           file_id, status_code, response.status_code)
            return False
        logger.info(
            f"callback_file_api 调用成功 状态:{status_code} 状态码: {response.status_code} ")
        return True

    except requests.exceptions.HTTPError as http_err:
        logger.info(f"HTTP 错误: {http_err}")
    except requests.exceptions.RequestException as req_err:
        logger.info(f"请求异常: {req_err}")
    return False


def callback_other_api(file_id, status_code, callback_url, message: str = ""):
    data = {
        "file_id": file_id,
        "status": status_code,
        "message": message,
        "percent": percent_map.get(status_code, 0)
    }
    try:
        response = requests.post(callback_url, json=data, timeout=HTTP_TIMEOUT_SECONDS)
        response.raise_for_status()
        if not 200 <= response.status_code < 300:
            logger.warning("业务回调返回非成功状态 file_id=%s status=%s http_status=%s",
                           file_id, status_code, response.status_code)
            return False
        logger.info(
            f"callback_other_api 调用成功 状态:{status_code} 状态码: {response.status_code} ")
        return True

    except requests.exceptions.HTTPError as http_err:
        logger.info(f"HTTP 错误: {http_err}")
    except requests.exceptions.RequestException as req_err:
        logger.info(f"请求异常: {req_err}")
    return False


def api_get_result_service(file_id, parse_type="all"):
    if parse_type == ParseType.All.value and parser_context.parse_result_cache_provider:
        layout_cache = parser_context.parse_result_cache_provider.get_parse_result(file_id, ParseType.LAYOUT.value)
        domtree_cache = parser_context.parse_result_cache_provider.get_parse_result(file_id, ParseType.DOMTREE.value)
        markdown_cache = parser_context.parse_result_cache_provider.get_parse_result(file_id, ParseType.MARKDOWN.value)
        if not layout_cache and not domtree_cache and not markdown_cache:
            raise HTTPException(status_code=404, detail="解析结果不存在")
        return {
            "layout_result": layout_cache,
            "domtree_result": domtree_cache,
            "markdown_result": markdown_cache
        }

    if parser_context.parse_result_cache_provider:
        cache_result = parser_context.parse_result_cache_provider.get_parse_result(file_id, parse_type)
        if not cache_result:  # 解析结果不存在
            raise HTTPException(status_code=404, detail="解析结果不存在")
        return {parse_type + "_result": cache_result}
    else:
        raise HTTPException(status_code=404, detail="解析结果存储未实现")


def pdf_parse(contents: bytes = None):
    converter = PDFConverter(stream=contents)
    dom_tree = converter.dom_tree_parse(
        remove_watermark=True,
        parse_stream_table=False
    )
    return dom_tree, dom_tree.to_markdown()


def convert_docx_to_pdf_task(file_info, callbacks: list):
    """DOCX转PDF任务"""
    file_id = file_info["id"]
    file_name = file_info["filename"]
    file_meta = file_info.get("file_meta", {})
    logger.info(f"convert_docx_to_pdf_task 开始转换 file_id:{file_id}")
    start_time = time.time()

    file_extension = general_util.get_file_type(file_name)
    if file_extension not in ['doc', 'docx']:
        logger.warning(f"文件类型不是DOCX/DOC，无需转换 file_id:{file_id}, 文件类型:{file_extension}")
        _require_terminal_progress(file_id, DOCX_TO_PDF_FAIL, callbacks)
        return None

    result = None
    try:
        callback_parse_progress(file_id, DOCX_TO_PDF_BEGIN, callbacks)
        contents = file_api_retrieve_file(file_id)
        pdf_stream, pdf_file_name = convert_docx_to_pdf(file_name, contents)
        if pdf_stream:
            uploaded = file_api_upload_pdf(pdf_stream, file_id, file_meta)
            if not isinstance(uploaded, dict) or not uploaded or "error" in uploaded:
                raise RuntimeError(f'PDF upload failed for {file_id}')
            result = {
                "pdf_file_name": pdf_file_name,
                "pdf_stream": pdf_stream,
                "upload_result": uploaded,
            }
        else:
            logger.error(f"DOCX转换PDF失败 file_id:{file_id}")
    except requests.RequestException:
        _report_failed_task(file_id, DOCX_TO_PDF_FAIL, callbacks)
        raise
    except Exception as error:
        logger.error(f"DOCX转换PDF过程出错 file_id:{file_id}, 错误信息: {error}")

    status = DOCX_TO_PDF_FINISH if result else DOCX_TO_PDF_FAIL
    _require_terminal_progress(file_id, status, callbacks)
    if result:
        logger.info("DOCX转换完成 file_id=%s duration=%.2fs", file_id, time.time() - start_time)
    return result

# -*- coding: utf-8 -*-
# ===============================================================
#
#    Copyright (C) 2024 Beike, Inc. All Rights Reserved.
#
#    @Create Author : luxu
#    @Create Time   : 2024/11/14
#    @Description   : 
#
# ===============================================================

from doc_parser.context import parser_context, logger_context
logger = logger_context.get_logger()
from doc_parser.layout_parser.layout.simple_block import SimpleBlock
from services.constants import IMAGE
from services.layout_parse_utils import get_s3_links_for_simple_block_batch


def layout_parse(image):
    image_url, ocr_text = parser_context.image_provider.get_pic_url_and_ocr(
        image, parser_context.get_user()
    )

    result_text = ocr_text
    result_json = get_s3_links_for_simple_block_batch([
        SimpleBlock(text=image_url, type=IMAGE, ocr_text=ocr_text)
    ])
    return result_json, result_text

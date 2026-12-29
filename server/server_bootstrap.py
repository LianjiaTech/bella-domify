
# 服务最先启动模块，在容器启动之前，用于初始化一些信息
from doc_parser.context import logger_context
from settings import settings_path
from settings.ini_config import init_config
from settings.logging import init_logger
import os
import signal

init_config(settings_path)
# 初始化日志配置
def _setup_logger():
    document_parser_logger = init_logger()
    # 注册日志记录器
    logger_context.register_logger(document_parser_logger)

_setup_logger()


def _log_termination_signal(signum, _frame):
    logger = logger_context.get_logger()
    logger.error(
        "主进程收到终止信号 signal=%s signal_name=%s pid=%s ppid=%s",
        signum,
        signal.Signals(signum).name,
        os.getpid(),
        os.getppid(),
    )


signal.signal(signal.SIGTERM, _log_termination_signal)
signal.signal(signal.SIGINT, _log_termination_signal)

import sys

from loguru import logger


def configure_logging(level="INFO"):
    logger.remove()
    logger.add(
        sys.stderr,
        level=level,
        format="<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | <level>{level: <8}</level> | "
               "{thread.name} | <cyan>{name}:{line}</cyan> | <level>{message}</level>",
        backtrace=False,
        diagnose=False,
    )

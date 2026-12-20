import logging.config

from icd.security import local_log_config


def test_local_logs_rotate_and_have_bounded_backups(tmp_path):
    names = ("uvicorn", "uvicorn.error", "uvicorn.access")
    original = {
        name: (
            logging.getLogger(name).handlers[:],
            logging.getLogger(name).level,
            logging.getLogger(name).propagate,
        )
        for name in names
    }
    config = local_log_config(tmp_path, max_bytes=256, backups=2)
    logging.config.dictConfig(config)
    try:
        logger = logging.getLogger("uvicorn.error")
        for _ in range(50):
            logger.info("controlled verification message with no credentials")
        files = list((tmp_path / "logs").glob("server.log*"))
        assert 1 <= len(files) <= 3
        assert all(file.stat().st_size < 512 for file in files)
    finally:
        for handler in logging.getLogger("uvicorn.error").handlers:
            handler.close()
        for name, (handlers, level, propagate) in original.items():
            logger = logging.getLogger(name)
            logger.handlers = handlers
            logger.setLevel(level)
            logger.propagate = propagate

import logging

from imocam.logsetup import setup_logging


def test_password_redacted(tmp_path):
    setup_logging(tmp_path, ["p@ss"])
    log = logging.getLogger("imocam.test")
    log.warning("rtsp://admin:p%40ss@192.168.1.12/x")
    log.warning("pw is %s", "p@ss")
    for h in logging.getLogger().handlers:
        h.flush()
    text = (tmp_path / "imocam.log").read_text(encoding="utf-8")
    assert "***" in text and "p@ss" not in text and "p%40ss" not in text
    for h in list(logging.getLogger().handlers):
        h.close()
        logging.getLogger().removeHandler(h)

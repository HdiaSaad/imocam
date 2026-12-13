"""The LAN socket opens and closes with the "Accès depuis les autres appareils" switch."""
import threading

from imocam.config import Config
from imocam.lan import LanListener

CFG = Config(camera_ip="192.168.1.12", password="p", lan_ip="192.168.1.9",
             web_password="long enough pw")


class FakeServer:
    def __init__(self):
        self.closed = threading.Event()

    def run(self):
        self.closed.wait(5)

    def close(self):
        self.closed.set()


class FakeCreate:
    def __init__(self, fail_first=False):
        self.calls, self.servers, self.fail_first = [], [], fail_first

    def __call__(self, app, listen, threads):
        self.calls.append(listen)
        if self.fail_first and len(self.calls) == 1:
            raise OSError("address not available")
        self.servers.append(FakeServer())
        return self.servers[-1]


def test_apply_on_then_off():
    create = FakeCreate()
    lan = LanListener(object(), CFG, create=create)
    lan.apply(True)
    assert create.calls == ["192.168.1.9:8765"] and lan.listening
    lan.apply(False)
    assert create.servers[0].closed.is_set() and not lan.listening


def test_apply_on_twice_creates_once():
    create = FakeCreate()
    lan = LanListener(object(), CFG, create=create)
    lan.apply(True)
    lan.apply(True)
    assert len(create.calls) == 1
    lan.close()


def test_missing_lan_ip_is_logged_and_retried(caplog):
    create = FakeCreate(fail_first=True)
    lan = LanListener(object(), CFG, create=create)
    lan.apply(True)
    assert not lan.listening and "192.168.1.9" in caplog.text
    lan.apply(True)
    assert lan.listening
    lan.close()
    assert not lan.listening


def test_no_lan_ip_never_listens():
    create = FakeCreate()
    lan = LanListener(object(), Config(camera_ip="x", password="p"), create=create)
    lan.apply(True)
    assert create.calls == [] and not lan.listening


def test_keep_applied_retries_until_the_lan_ip_is_back():
    create = FakeCreate(fail_first=True)
    lan = LanListener(object(), CFG, create=create)
    stop = threading.Event()
    t = threading.Thread(target=lan.keep_applied, args=(lambda: True, stop, 0.01))
    t.start()
    for _ in range(200):
        if lan.listening:
            break
        stop.wait(0.01)
    stop.set()
    t.join(2)
    assert lan.listening and len(create.calls) == 2
    lan.close()


def test_switching_off_cuts_open_connections_and_frees_threads():
    """A real waitress server: an endless LAN stream stops at once, no worker thread left."""
    import socket
    import time

    def app(environ, start_response):
        start_response("200 OK", [("Content-Type", "video/mp4")])

        def body():
            while True:
                time.sleep(0.05)
                yield b"x" * 100
        return body()

    cfg = Config(camera_ip="x", password="p", lan_ip="127.0.0.1", web_port=0,
                 web_password="long enough pw")
    lan = LanListener(app, cfg, threads=4)
    lan.apply(True)
    port = lan._server.effective_port
    client = socket.create_connection(("127.0.0.1", port), timeout=3)
    client.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
    assert client.recv(100)  # streaming
    lan.apply(False)
    client.settimeout(3)
    t0 = time.monotonic()
    try:
        while client.recv(65536):
            assert time.monotonic() - t0 < 2, "stream still flowing after switch-off"
    except (ConnectionError, OSError):
        pass
    client.close()
    for _ in range(100):
        if not [t for t in threading.enumerate() if t.name.startswith("waitress-")]:
            break
        time.sleep(0.05)
    assert not [t for t in threading.enumerate() if t.name.startswith("waitress-")]

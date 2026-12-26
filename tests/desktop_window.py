"""Read and operate the real GitHub Desktop window through its debugging port.

Only for qualification. Desktop is an Electron application, so its own window
answers the Chrome DevTools Protocol. Input is sent as real mouse and keyboard
events. Nothing here calls into Desktop's code or changes its stored state.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import time
import urllib.request


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as server:
        return server.getsockname()[1]


class Window:
    def __init__(self, port: int, timeout: float = 90):
        deadline = time.monotonic() + timeout
        while True:
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=5) as response:
                    pages = [page for page in json.load(response)
                             if page["type"] == "page" and "index.html" in page["url"]]
                if pages:
                    break
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError("GitHub Desktop showed no window.")
            time.sleep(0.5)
        self._next, self._buffer = 0, b""
        self._socket = socket.create_connection(("127.0.0.1", port), timeout=60)
        path = pages[0]["webSocketDebuggerUrl"].split(str(port), 1)[1]
        key = base64.b64encode(os.urandom(16)).decode()
        self._socket.sendall((f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
                              f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                              "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        while b"\r\n\r\n" not in self._buffer:
            self._more()
        head, self._buffer = self._buffer.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise OSError(f"Desktop refused the debugging connection: {head[:80]!r}")

    def close(self) -> None:
        self._socket.close()

    def _more(self) -> None:
        data = self._socket.recv(65536)
        if not data:
            raise OSError("GitHub Desktop closed the debugging connection.")
        self._buffer += data

    def _take(self, size: int) -> bytes:
        while len(self._buffer) < size:
            self._more()
        data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data

    def _message(self) -> dict:
        parts = b""
        while True:
            first, second = self._take(2)
            size = second & 127
            if size > 125:
                size = struct.unpack("!H" if size == 126 else "!Q", self._take(2 if size == 126 else 8))[0]
            data = self._take(size)
            if first & 15 in (0, 1, 2):
                parts += data
                if first & 128:
                    return json.loads(parts)
            elif first & 15 == 8:
                raise OSError("GitHub Desktop closed the debugging connection.")

    def call(self, method: str, **params) -> dict:
        self._next += 1
        data = json.dumps({"id": self._next, "method": method, "params": params}).encode()
        size = (bytes([128 | len(data)]) if len(data) < 126 else b"\xfe" + struct.pack("!H", len(data))
                if len(data) < 65536 else b"\xff" + struct.pack("!Q", len(data)))
        mask = os.urandom(4)
        self._socket.sendall(b"\x81" + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
        while (message := self._message()).get("id") != self._next:
            pass
        if "error" in message:
            raise OSError(f"{method}: {message['error']}")
        return message["result"]

    def read(self, expression: str):
        """Evaluate a reading expression in the window."""
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True)
        if "exceptionDetails" in result:
            raise ValueError(str(result["exceptionDetails"])[:500])
        return result["result"].get("value")

    def text(self) -> str:
        return self.read("document.body.innerText") or ""

    def wait(self, expression: str, what: str, timeout: float = 60):
        deadline = time.monotonic() + timeout
        while not (value := self.read(expression)):
            if time.monotonic() >= deadline:
                raise TimeoutError(f"GitHub Desktop did not show {what}. It shows:\n{self.text()[:2000]}")
            time.sleep(0.25)
        return value

    def click(self, selector: str, label: str = "") -> None:
        """Click the visible, enabled element that has exactly this selector and text."""
        x, y = self.wait(f"""(() => {{
            const item = [...document.querySelectorAll({json.dumps(selector)})].find(e =>
                e.offsetParent && !e.disabled && e.getAttribute('aria-disabled') !== 'true' &&
                (!{json.dumps(label)} || e.innerText.trim() === {json.dumps(label)}));
            if (!item) return null;
            item.scrollIntoView({{block: 'center'}});
            const box = item.getBoundingClientRect(), x = box.x + box.width / 2, y = box.y + box.height / 2;
            // Something above the element, such as a closing dialog, would take the click.
            const top = document.elementFromPoint(x, y);
            return top && (item.contains(top) || top.contains(item)) ? [x, y] : null;
        }})()""", f"{label or selector}")
        for kind in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    def click_until(self, selector: str, label: str, done: str, what: str) -> None:
        """Repeat a click: Desktop ignores input for a moment after a dialog opens."""
        for _ in range(20):
            self.click(selector, label)
            try:
                self.wait(done, what, timeout=2)
                return
            except TimeoutError:
                if not self.read(f"[...document.querySelectorAll({json.dumps(selector)})]"
                                 f".some(e => e.innerText.trim() === {json.dumps(label)})"):
                    break  # The click worked. Only its effect needs more time.
        self.wait(done, what)

    def type(self, selector: str, text: str) -> None:
        self.click(selector)
        self.wait(f"document.activeElement === document.querySelector({json.dumps(selector)})", "the input focus")
        self.read("document.activeElement.select()")
        self.call("Input.insertText", text=text)
        self.wait(f"document.querySelector({json.dumps(selector)}).value === {json.dumps(text)}", "the typed text")

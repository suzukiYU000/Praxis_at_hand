from __future__ import annotations

from concurrent.futures import Future
from queue import Empty, Queue
from threading import Event, Thread
from typing import Any


class TkClipboard:
    """Keep ownership of an X11 clipboard selection on a dedicated Tk thread."""

    def __init__(self, timeout: float = 5.0) -> None:
        self.timeout = timeout
        self._requests: Queue[tuple[str, str | None, Future[Any]]] = Queue()
        self._ready = Event()
        self._startup_error: BaseException | None = None
        self._thread = Thread(target=self._run, name="praxis-clipboard", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("Tkクリップボードの起動がタイムアウトしました。")
        if self._startup_error is not None:
            raise RuntimeError(f"Tkクリップボードを起動できません: {self._startup_error}")

    def get_text(self) -> str:
        return str(self._request("get"))

    def set_text(self, text: str) -> None:
        self._request("set", text)

    def stop(self) -> None:
        if not self._thread.is_alive():
            return
        try:
            self._request("stop")
        except Exception:
            pass
        self._thread.join(timeout=self.timeout)

    def _request(self, operation: str, payload: str | None = None) -> Any:
        if not self._thread.is_alive():
            raise RuntimeError("Tkクリップボードが停止しています。")
        future: Future[Any] = Future()
        self._requests.put((operation, payload, future))
        return future.result(timeout=self.timeout)

    def _run(self) -> None:
        root = None
        try:
            import tkinter as tk

            root = tk.Tk()
            root.withdraw()
            self._ready.set()

            def drain() -> None:
                should_stop = False
                while True:
                    try:
                        operation, payload, future = self._requests.get_nowait()
                    except Empty:
                        break
                    try:
                        if operation == "get":
                            try:
                                value = root.clipboard_get()
                            except tk.TclError as exc:
                                raise RuntimeError(
                                    "PCのクリップボードに読み取れるテキストがありません。"
                                ) from exc
                            future.set_result(value)
                        elif operation == "set":
                            root.clipboard_clear()
                            root.clipboard_append(payload or "")
                            root.update_idletasks()
                            future.set_result(None)
                        elif operation == "stop":
                            future.set_result(None)
                            should_stop = True
                        else:
                            raise ValueError(f"未知のクリップボード操作です: {operation}")
                    except BaseException as exc:
                        future.set_exception(exc)
                if should_stop:
                    root.quit()
                else:
                    root.after(15, drain)

            root.after(0, drain)
            root.mainloop()
        except BaseException as exc:
            self._startup_error = exc
            self._ready.set()
            while True:
                try:
                    _operation, _payload, future = self._requests.get_nowait()
                except Empty:
                    break
                future.set_exception(exc)
        finally:
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass


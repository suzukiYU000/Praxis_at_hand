from __future__ import annotations

import multiprocessing
from multiprocessing.connection import Connection
from threading import Lock
from typing import Any


def _clipboard_process(connection: Connection) -> None:
    """Own Tk and the X11 selection in a process whose main thread created it."""
    root = None
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        connection.send((True, None))

        def drain() -> None:
            should_stop = False
            while connection.poll():
                operation, payload = connection.recv()
                try:
                    if operation == "get":
                        try:
                            value = root.clipboard_get()
                        except tk.TclError as exc:
                            raise RuntimeError(
                                "No text in PC clipboard."
                            ) from exc
                        connection.send((True, value))
                    elif operation == "set":
                        root.clipboard_clear()
                        root.clipboard_append(payload or "")
                        root.update_idletasks()
                        connection.send((True, None))
                    elif operation == "stop":
                        connection.send((True, None))
                        should_stop = True
                    else:
                        raise ValueError(f"Unknown clipboard operation: {operation}")
                except BaseException as exc:
                    connection.send((False, str(exc)))
            if should_stop:
                root.quit()
            else:
                root.after(15, drain)

        root.after(0, drain)
        root.mainloop()
    except BaseException as exc:
        try:
            connection.send((False, str(exc)))
        except (BrokenPipeError, EOFError, OSError):
            pass
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        connection.close()


class TkClipboard:
    """Keep ownership of an X11 clipboard selection in an isolated Tk process."""

    def __init__(self, timeout: float = 5.0) -> None:
        self.timeout = timeout
        self._lock = Lock()
        context = multiprocessing.get_context("spawn")
        self._connection, child_connection = context.Pipe()
        self._process = context.Process(
            target=_clipboard_process,
            args=(child_connection,),
            name="praxis-clipboard",
            daemon=True,
        )
        self._process.start()
        child_connection.close()
        try:
            succeeded, value = self._receive()
        except Exception:
            self.stop()
            raise
        if not succeeded:
            self.stop()
            raise RuntimeError(f"Could not start clipboard service: {value}")

    def get_text(self) -> str:
        return str(self._request("get"))

    def set_text(self, text: str) -> None:
        self._request("set", text)

    def stop(self) -> None:
        if not self._process.is_alive():
            self._connection.close()
            return
        try:
            self._request("stop")
        except Exception:
            pass
        self._process.join(timeout=self.timeout)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(timeout=1)
        self._connection.close()

    def _request(self, operation: str, payload: str | None = None) -> Any:
        with self._lock:
            if not self._process.is_alive():
                raise RuntimeError("Clipboard service stopped.")
            self._connection.send((operation, payload))
            succeeded, value = self._receive()
            if not succeeded:
                raise RuntimeError(str(value))
            return value

    def _receive(self) -> tuple[bool, Any]:
        if not self._connection.poll(self.timeout):
            raise RuntimeError("Clipboard timed out.")
        try:
            succeeded, value = self._connection.recv()
        except EOFError as exc:
            raise RuntimeError("Clipboard service exited unexpectedly.") from exc
        return bool(succeeded), value

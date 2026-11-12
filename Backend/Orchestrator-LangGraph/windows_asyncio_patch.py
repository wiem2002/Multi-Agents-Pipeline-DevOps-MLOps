"""Patch critique Windows Python 3.8-3.13 asyncio Proactor connection reset bug (WinError 10054)."""
import asyncio
import socket
import sys

def apply_windows_asyncio_patch():
    if sys.platform != "win32":
        return
    try:
        from asyncio.proactor_events import _ProactorBasePipeTransport

        def _safe_call_connection_lost(self, exc):
            if getattr(self, "_called_connection_lost", False):
                return
            try:
                if getattr(self, "_protocol", None) is not None:
                    self._protocol.connection_lost(exc)
            except Exception:
                pass
            finally:
                sock = getattr(self, "_sock", None)
                if sock is not None:
                    try:
                        if hasattr(sock, "shutdown") and sock.fileno() != -1:
                            sock.shutdown(socket.SHUT_RDWR)
                    except (ConnectionResetError, OSError):
                        pass
                    try:
                        sock.close()
                    except (ConnectionResetError, OSError):
                        pass
                    self._sock = None
                server = getattr(self, "_server", None)
                if server is not None:
                    try:
                        server._detach(self)
                    except Exception:
                        pass
                    self._server = None
                self._called_connection_lost = True

        _ProactorBasePipeTransport._call_connection_lost = _safe_call_connection_lost
    except Exception:
        pass

apply_windows_asyncio_patch()

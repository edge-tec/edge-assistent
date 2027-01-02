"""Shared video transport diagnostics. Never display URLs with provider tokens."""
import asyncio
import socket
import ssl

import requests


def failure(exc):
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        kind = type(exc).__name__
        if isinstance(exc, socket.gaierror) or kind in ("NameResolutionError", "ClientConnectorDNSError"):
            return "dns_error"
        if isinstance(exc, (ssl.SSLError, requests.exceptions.SSLError)) or kind == "ClientConnectorCertificateError":
            return "tls_error"
        if isinstance(exc, requests.exceptions.ProxyError) or kind in ("ClientProxyConnectionError","ClientHttpProxyError"):
            return "proxy_error"
        if kind == "WSServerHandshakeError":
            return "websocket_error"
        if isinstance(exc, (TimeoutError, requests.Timeout)):
            return "timeout"
        if isinstance(exc, ConnectionError) or kind in ("ClientConnectorError", "ServerDisconnectedError"):
            fallback = "disconnected"
        else:
            fallback = "unknown"
        child = exc.__cause__ or exc.__context__
        if child is None:
            return fallback
        exc = child
    return "unknown"


async def save_speech(text, voice, rate, clip, marks=None, timeout=120):
    import edge_tts

    async def run():
        for attempt in range(3):
            try:
                # Each stream is single-use. save() truncates both files on retry.
                options = {"boundary":"WordBoundary"} if marks else {}
                speech = edge_tts.Communicate(text, voice, rate=rate, **options)
                await speech.save(str(clip), str(marks) if marks else None)
                return
            except Exception as exc:
                if attempt == 2 or failure(exc) not in ("dns_error","timeout","disconnected"):
                    raise
                await asyncio.sleep(2**attempt)

    await asyncio.wait_for(run(), timeout=timeout)

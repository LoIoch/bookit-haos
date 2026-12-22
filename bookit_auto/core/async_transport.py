"""Native asynchronous HTTPS transport for the shared booking protocol.

Only transport changes: the same URL/redirect/form validation runs above it.
No hidden HTTP retries, redirects, proxy environment or browser.
"""
from datetime import timedelta
from http.cookiejar import MozillaCookieJar
import ssl
import certifi
import time
from types import SimpleNamespace
import httpx
import requests

# TLS settings are immutable after construction; sessions and cookies are not shared.
_TLS_CONTEXT=ssl.create_default_context(cafile=certifi.where())

def _ssl_failure(exc):
    seen=set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc,ssl.SSLError):return True
        seen.add(id(exc));exc=exc.__cause__ or exc.__context__
    return False

class AsyncSession:
    def __init__(self,*,transport=None):
        self.headers=requests.utils.default_headers()
        self.cookies=MozillaCookieJar()
        self.hooks={'response':[]}
        self.trust_env=False
        self._client=None
        self._transport=transport
    def _open(self):
        if self._client is None:
            self._client=httpx.AsyncClient(cookies=self.cookies,headers=self.headers,
                follow_redirects=False,trust_env=False,transport=self._transport,verify=_TLS_CONTEXT,
                limits=httpx.Limits(max_connections=4,max_keepalive_connections=4,keepalive_expiry=75))
        return self._client
    async def request(self,method,url,*,data=None,files=None,headers=None,timeout=(15,45),allow_redirects=False):
        if allow_redirects:raise ValueError('automatic_redirects_forbidden')
        # Preserve the form and multipart encoding of the proven requests path,
        # including repeated fields and the multipart final confirmation.
        prepared=requests.Request(method,url,data=data,files=files,headers=headers).prepare()
        merged=requests.structures.CaseInsensitiveDict(self.headers);merged.update(prepared.headers)
        conn,read=timeout if isinstance(timeout,tuple) else (timeout,timeout)
        timer=httpx.Timeout(read,connect=conn,write=read,pool=conn)
        client=self._open()
        start=time.monotonic()
        try:
            req=client.build_request(method,prepared.url,content=prepared.body,headers=dict(merged),timeout=timer)
            raw=await client.send(req,stream=True,follow_redirects=False)
            elapsed=time.monotonic()-start
            try:body=await raw.aread()
            finally:await raw.aclose()
        except httpx.TimeoutException as exc:
            raise requests.Timeout('async_http_timeout') from exc
        except httpx.RequestError as exc:
            if _ssl_failure(exc):raise requests.exceptions.SSLError('async_tls_error') from exc
            if isinstance(exc,(httpx.NetworkError,httpx.RemoteProtocolError)):
                raise requests.ConnectionError('async_http_connection') from exc
            raise requests.RequestException('async_http_error') from exc
        # The existing evidence and business parsers work on requests.Response.
        # This is an in-memory adapter, not a blocking requests network call.
        response=requests.Response()
        response.status_code=raw.status_code;response.url=str(raw.url)
        response.headers=requests.structures.CaseInsensitiveDict(raw.headers)
        response._content=body;response._content_consumed=True
        response.encoding=requests.utils.get_encoding_from_headers(response.headers)
        response.elapsed=timedelta(seconds=elapsed)
        response.request=SimpleNamespace(method=req.method,url=str(req.url),headers=requests.structures.CaseInsensitiveDict(req.headers),body=prepared.body)
        response.history=[]
        for hook in self.hooks['response']:hook(response)
        return response
    async def close(self):
        if self._client is not None:
            await self._client.aclose()
            self._client=None

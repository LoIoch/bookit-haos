"""One event loop for all native asynchronous booking operations.

The coordinator owns admission, identities and the persisted recovery journal.
This executor returns ordinary concurrent futures, compatible with that loop.
"""
import asyncio
import threading
import concurrent.futures
import haos
import async_transport  # Initialize TLS before dispatch, fail early if unavailable.

STORAGE_WORKERS=4

class BookingExecutor:
    def __init__(self):
        self.loop=None
        self.ready=threading.Event()
        self.lock=threading.Lock()
        self.pending=set()
        self.closed=False
        self.thread=threading.Thread(target=self._run,name='bookit-async-http',daemon=True)
        self.thread.start()
        if not self.ready.wait(10) or self.loop is None:raise RuntimeError("booking_event_loop_unavailable")
    def _run(self):
        try:
            with asyncio.Runner() as runner:
                loop=runner.get_loop()
                loop.set_default_executor(concurrent.futures.ThreadPoolExecutor(max_workers=STORAGE_WORKERS,thread_name_prefix="bookit-storage"))
                self.loop=loop
                self.ready.set()
                loop.run_forever()
        finally:self.ready.set()
    def submit(self,kind,cfg,root,now,opening=None):
        if kind not in ('booking','diagnostic'):raise ValueError('unknown_async_operation')
        with self.lock:
            if self.closed:raise RuntimeError('booking_executor_closed')
            future=asyncio.run_coroutine_threadsafe(haos.run_async(cfg,root,now,kind=='booking',opening),self.loop)
            self.pending.add(future)
        future.add_done_callback(self._forget)
        return future
    def _forget(self,future):
        with self.lock:self.pending.discard(future)
    def shutdown(self):
        with self.lock:
            if self.closed:return
            self.closed=True;pending=list(self.pending)
        # Do not cancel a possibly submitted real booking during orderly shutdown.
        concurrent.futures.wait(pending)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join()

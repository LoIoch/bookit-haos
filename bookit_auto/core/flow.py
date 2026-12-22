"""One protocol implementation, with synchronous and asynchronous effect drivers.

A flow yields explicit calls, waits and storage work. Both drivers feed results
and exceptions back into the same generator, so validation and recovery cannot
silently diverge between diagnostic and live execution.
"""
import asyncio
import functools
import inspect
from dataclasses import dataclass

@dataclass(frozen=True)
class Effect:
    fn: object
    args: tuple
    kwargs: dict
    mode: str = 'call'
    alternative: object = None

def call(fn,*args,**kwargs):return Effect(fn,args,kwargs)
def blocking(fn,*args,**kwargs):return Effect(fn,args,kwargs,'blocking')
def wait(seconds,sleep):return Effect(sleep,(seconds,),{},'wait')
def choice(sync,asynchronous,*args,**kwargs):return Effect(sync,args,kwargs,'choice',asynchronous)

def _sync(effect):
    return effect.fn(*effect.args,**effect.kwargs)

async def _async(effect):
    fn,args,kwargs=effect.fn,effect.args,effect.kwargs
    if effect.mode=='wait':return await asyncio.sleep(args[0])
    if effect.mode=='blocking':return await asyncio.to_thread(fn,*args,**kwargs)
    if effect.mode=='choice':fn=effect.alternative
    # Resolve bound methods and partials without replacing any global functions.
    if isinstance(fn,functools.partial):
        args=fn.args+args;kwargs={**(fn.keywords or {}),**kwargs};fn=fn.func
    impl=getattr(getattr(fn,'__func__',fn),'__dict__',{}).get('_async_flow')
    if impl is not None:
        if inspect.ismethod(fn):args=(fn.__self__,)+args
        return await impl(*args,**kwargs)
    result=fn(*args,**kwargs)
    return await result if inspect.isawaitable(result) else result

def _drive_sync(gen):
    try:
        try:effect=next(gen)
        except StopIteration as end:return end.value
        while True:
            try:result=_sync(effect)
            except BaseException as exc:
                try:effect=gen.throw(exc)
                except StopIteration as end:return end.value
            else:
                try:effect=gen.send(result)
                except StopIteration as end:return end.value
    finally:gen.close()

async def _drive_async(gen):
    try:
        try:effect=next(gen)
        except StopIteration as end:return end.value
        while True:
            try:result=await _async(effect)
            except BaseException as exc:
                try:effect=gen.throw(exc)
                except StopIteration as end:return end.value
            else:
                try:effect=gen.send(result)
                except StopIteration as end:return end.value
    finally:gen.close()

def protocol(fn):
    @functools.wraps(fn)
    def sync(*args,**kwargs):return _drive_sync(fn(*args,**kwargs))
    @functools.wraps(fn)
    async def asynchronous(*args,**kwargs):return await _drive_async(fn(*args,**kwargs))
    sync._async_flow=asynchronous
    return sync

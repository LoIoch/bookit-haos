"""Offline native async benchmark (synthetic protocol, no external traffic).

Run from any directory: python tools/benchmark_async.py [1|4|8|12]
Each invocation measures one account count in a fresh interpreter.
"""
import asyncio, concurrent.futures, contextlib, io, sys, tempfile, time
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'bookit_auto'/'core'))
import app, configuration, diagnostic_bookit, haos
from async_executor import STORAGE_WORKERS
from test_beta25 import Scenario

def pss():
    try:
        for line in Path('/proc/self/smaps_rollup').read_text().splitlines():
            if line.startswith('Pss:'):return int(line.split()[1])/1024
    except OSError:pass
    return 0.0

class SlowScenario(Scenario):
    async def handle(self,req):
        await asyncio.sleep(.05)
        return await super().handle(req)

async def run(n):
    asyncio.get_running_loop().set_default_executor(concurrent.futures.ThreadPoolExecutor(max_workers=STORAGE_WORKERS))
    day=datetime.now(configuration.TZ).date()+timedelta(days=4)
    scenarios=[SlowScenario(159900+i,day) for i in range(n)]
    byseat={s.seat:s for s in scenarios}
    base=pss();samples=[base];stopped=False
    async def sample():
        while not stopped:
            samples.append(pss());await asyncio.sleep(.02)
    with tempfile.TemporaryDirectory() as d,patch.object(diagnostic_bookit,'async_memory_client',side_effect=lambda:byseat[app.context().IDS['seat_id']].client()):
        task=asyncio.create_task(sample());started=time.monotonic()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                results=await asyncio.gather(*(haos.run_async(s.config(),Path(d)/str(s.seat),datetime.now(configuration.TZ),True) for s in scenarios))
        finally:
            stopped=True;await task
        elapsed=time.monotonic()-started
    print(f'{n:2d} accounts: {elapsed:.3f}s | {results.count("confirmed")}/{n} success | PSS baseline {base:.1f} MiB peak {max(samples):.1f} MiB | {sum(len(s.paths) for s in scenarios)} exchanges')
    if any(v!='confirmed' for v in results):raise SystemExit(1)

if __name__=='__main__':
    count=int(sys.argv[1]) if len(sys.argv)>1 else 4
    if not 1<=count<=12:raise SystemExit('Choose between 1 and 12 synthetic accounts.')
    asyncio.run(run(count))

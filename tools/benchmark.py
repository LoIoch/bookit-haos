"""Synthetic wait-bound benchmark, no HTTP/network or credentials."""
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from time import perf_counter,sleep

def task(delay):sleep(delay);return delay

def main():
    with ProcessPoolExecutor(max_workers=4,mp_context=get_context('spawn')) as pool:
        list(pool.map(task,[.15]*4)) # exclude cold startup from measurements
        print('accounts,sequential_s,concurrent_s,speedup')
        for n in (1,2,5,10,20):
            t=perf_counter();[task(.2) for _ in range(n)];serial=perf_counter()-t
            t=perf_counter();list(pool.map(task,[.2]*n));parallel=perf_counter()-t
            print(f'{n},{serial:.3f},{parallel:.3f},{serial/parallel:.2f}')
if __name__=='__main__':main()

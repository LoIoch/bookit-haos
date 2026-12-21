"""HAOS production entry point for the multi-account beta."""
import os,fcntl,json,signal
from pathlib import Path
from persistence import ensure_directory
import accounts,coordinator,dashboard_v1,mail_v1,mail_sync,mqtt_v1,report_web

def main():
    os.umask(0o077);root=Path('/data/bookit');ensure_directory(root)
    with (root/'process.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        try:legacy=json.loads(Path('/data/options.json').read_text())
        except (OSError,ValueError):legacy={}
        if not isinstance(legacy,dict):legacy={}
        store=accounts.Store(root,legacy)
        for account in store.list():
            try:report_web.initialize_incidents(store.root_for(account['id']))
            except (OSError,ValueError):print('Index des incidents indisponible',flush=True)
        coord=coordinator.Coordinator(store)
        coord.mail_listener=mail_v1.Listener(store)
        coord.mail_listener.start()
        coord.mail_listener.start_router(coord.stop)
        mail_sync.start(store,coord.stop)
        coord.start();mqtt_v1.start(store,coord.stop)
        def stop(*_):raise KeyboardInterrupt
        signal.signal(signal.SIGTERM,stop)
        try:dashboard_v1.start(store,coord)
        except KeyboardInterrupt:pass
        finally:coord.stop.set();coord.pool.shutdown(wait=True,cancel_futures=True)
if __name__=='__main__':main()

"""Real loopback HTTP round trip, never a request to the production service."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
import json, threading
import requests
import ha_location

FIXTURE_CODE='TEST-ONLY'
FIXTURE={'isCheckIn':True,'html':'<form id="s-lc-checkout-form"></form>','time':'Simulation'}

def roundtrip(post_form):
    """Use exactly the observed form names and a synthetic code, not a user's code."""
    expected={'latitude':[str(ha_location.CHU[0])],'longitude':[str(ha_location.CHU[1])],'email':[''],'code':[FIXTURE_CODE]}
    class Mock(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            try:
                n=int(self.headers.get('Content-Length','0'))
                valid=(self.path=='/r/checkin' and 0<n<=1024 and self.headers.get('Content-Type','').split(';')[0]=='application/x-www-form-urlencoded')
                valid=valid and parse_qs(self.rfile.read(n).decode(),keep_blank_values=True)==expected
            except (ValueError,UnicodeError):valid=False
            body=json.dumps(FIXTURE if valid else {'isCheckIn':False}).encode()
            self.send_response(200 if valid else 400);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    server=ThreadingHTTPServer(('127.0.0.1',0),Mock)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        with requests.Session() as s:
            s.trust_env=False
            return post_form(s,'http://127.0.0.1:'+str(server.server_port)+'/r/checkin',*ha_location.CHU,FIXTURE_CODE)
    finally:server.shutdown();server.server_close();thread.join(timeout=2)

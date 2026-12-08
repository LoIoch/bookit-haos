"""Read-only private diagnostics via Supervisor ingress. Never serves config/cookies."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from html import escape
import re, threading

NAME=re.compile(r'[0-9]{8}T[0-9]{6}-[a-f0-9]{8}\.json')
def valid_report_name(name):return bool(NAME.fullmatch(name))

def handler(root):
    root=Path(root)
    class Reports(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def reply(self,status,data,ctype,filename=None):
            self.send_response(status);self.send_header('Content-Type',ctype)
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'")
            if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
            self.end_headers();self.wfile.write(data)
        def do_GET(self):
            if self.client_address[0]!='172.30.32.2':
                self.reply(403,b'Forbidden','text/plain');return
            path=urlsplit(self.path).path
            if path in ('','/'):
                rows=[]
                for p in sorted((root/'reports').glob('*.json'),reverse=True):
                    if valid_report_name(p.name) and not p.is_symlink():
                        rows.append(f'<li><a href="reports/{escape(p.name)}">{escape(p.name)}</a></li>')
                latest='<p><a href="last-report.json">Télécharger le dernier rapport</a></p>' if (root/'last-report.json').is_file() else '<p>Aucun diagnostic pour le moment.</p>'
                page='<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Bookit — Diagnostics</title><style>body{font:16px system-ui;margin:2rem;line-height:1.6}a{color:inherit}li{margin:.5rem 0}</style><h1>Bookit Auto — Diagnostics</h1><p>Rapports locaux sans mot de passe, cookies ni jetons. Aucun envoi automatique.</p>'+latest+'<h2>Historique</h2><ul>'+''.join(rows)+'</ul></html>'
                self.reply(200,page.encode(),'text/html; charset=utf-8');return
            if path=='/last-report.json':p=root/'last-report.json'
            elif path.startswith('/reports/') and valid_report_name(path[len('/reports/'):]):p=root/'reports'/path[len('/reports/'):]
            else:self.reply(404,b'Not found','text/plain');return
            if p.is_symlink():self.reply(404,b'Not found','text/plain');return
            try:data=p.read_bytes()
            except OSError:self.reply(404,b'Not found','text/plain');return
            self.reply(200,data,'application/json; charset=utf-8',p.name)
    return Reports

def start(root):
    server=ThreadingHTTPServer(('0.0.0.0',8099),handler(root))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server

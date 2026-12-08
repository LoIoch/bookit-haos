"""Private dashboard and explicit manual booking via Supervisor ingress."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from html import escape
from datetime import datetime
import json, re, threading, secrets, hmac

NAME=re.compile(r'[0-9]{8}T[0-9]{6}-[a-f0-9]{8}\.json')
DAYS=('Lun','Mar','Mer','Jeu','Ven','Sam','Dim')
MODES={'idle':'En pause','diagnostic':'Diagnostic (sans confirmation)','schedule':'Automatique','invalid':'Configuration invalide'}
PHASES={'authentication':'Connexion ULiège','warmup':'Préparation HTTP','wait_opening':'Attente de l’ouverture','grid':'Disponibilités','cart':'Panier','bookit_sso':'Connexion Bookit','checkout':'Confirmation'}
FAILURES={'seat_metadata_unresolved':'Place non reconnue — vérifier le lien','manual_start_passed':'Heure de début dépassée','seat_metadata_ambiguous':'Identification de la place ambiguë','unavailable':'Aucune disponibilité','requested_interval_unavailable':'Créneau indisponible','opening_window_missed':'Fenêtre d’ouverture dépassée','booking_limit':'Limite de réservation','server_refused':'Demande refusée par Bookit','consent_declined':'Consentement requis','sso_not_reused':'Session SSO expirée','auth_page':'Authentification interactive nécessaire','http_error':'Erreur HTTP','unexpected_structure':'Réponse Bookit inattendue','not_confirmed':'Connexion non confirmée','duplicate_guard':'Date déjà soumise','error':'Erreur réseau','invalid':'Configuration invalide','stopped':'Erreur locale'}
CSS='''label{display:block;margin:8px 0;font-weight:600}input{display:block;width:100%;padding:10px;border:1px solid #9aabba;border-radius:8px;background:inherit;color:inherit;font:inherit;margin-top:4px}button{cursor:pointer;font:inherit}*{box-sizing:border-box}body{font:15px/1.5 system-ui,sans-serif;margin:0;background:#f2f5f8;color:#182738}main{max-width:980px;margin:auto;padding:20px}h1{font-size:25px;margin:0}h2{font-size:17px;margin:0 0 12px}p{margin:8px 0}.sub{color:#5d7186;font-size:13px}.top{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:16px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px}.card{background:white;border:1px solid #dfe6ed;border-radius:14px;padding:16px;margin-bottom:12px;min-width:0}.big{font-size:20px;font-weight:650;overflow-wrap:anywhere}.tag{display:inline-block;padding:3px 9px;border-radius:6px;background:#e8eef5;font-size:13px;font-weight:600}.ok{background:#d9efe6;color:#146246}.bad{background:#fce5e2;color:#8f2d2b}.warn{background:#fff0d6;color:#825211}.days{display:flex;gap:5px;flex-wrap:wrap;margin:8px 0}.day{padding:5px 8px;border:1px solid #dfe6ed;border-radius:6px}.chosen{background:#d9efe6;color:#146246;font-weight:bold}.line{display:flex;justify-content:space-between;gap:12px;padding:6px 0;border-bottom:1px solid #e8edf2}.line:last-child{border:0}.btn{display:inline-block;padding:8px 12px;border:1px solid #aebdcb;border-radius:8px;color:inherit;text-decoration:none;margin:4px 4px 4px 0}.primary{background:#245d85;color:white;border-color:#245d85}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:9px 5px;border-bottom:1px solid #dfe6ed}th{color:#5d7186}td:last-child{white-space:nowrap}.scroll{overflow-x:auto}a{color:inherit} .foot{font-size:12px;color:#5d7186} @media(prefers-color-scheme:dark){body{background:#14202b;color:#e5edf6}.card{background:#1e2d3b;border-color:#354858}.sub,.foot,th{color:#a7bacb}.line,th,td,.day{border-color:#354858}.tag{background:#354858}.ok,.chosen{background:#214939;color:#a8e8ce}.bad{background:#542e32;color:#ffc0bf}.warn{background:#513f24;color:#ffe1a1}}'''

def valid_report_name(name):return bool(NAME.fullmatch(name))
def safe(s):return escape(str(s if s is not None else '—'))
def date_label(value):
    try:
        d=datetime.fromisoformat(value);return f'{DAYS[d.weekday()]} {d:%d/%m/%Y}'+(f' à {d:%H:%M:%S}' if 'T' in value else '')
    except (ValueError,TypeError):return '—'
def duration(value):
    return f'{value/1000:.2f} s' if type(value) in (int,float) and 0<=value<10**10 else '—'
def read_report(path):
    try:
        if path.is_symlink() or path.stat().st_size>8*1024*1024:return None
        data=json.loads(path.read_text(encoding='utf-8'))
        if isinstance(data,dict) and isinstance(data.get('events'),list) and all(isinstance(e,dict) for e in data['events']):return data
    except (OSError,ValueError,TypeError):pass
    return None

def summarize(report):
    events=report.get('events',[])
    started=next((e for e in events if e.get('test')=='run_started'),{})
    result=next((e for e in reversed(events) if e.get('test')=='booking_result'),{})
    submitted=any(e.get('test')=='booking_confirmation' and e.get('result')=='sending_once' for e in events)
    ready=any(e.get('test')=='bookit_checkout_ready' and e.get('result')=='success' for e in events)
    terminal=next((e for e in reversed(events) if e.get('test') in ('booking','bookit_stop','auth_stop','network','configuration','local_error','booking_confirmation')), {})
    if result.get('result')=='confirmed':label,kind='Réservation confirmée','ok'
    elif submitted or result.get('result')=='unknown':label,kind='Résultat incertain — vérifier Bookit','warn'
    elif not report.get('complete'):label,kind='En cours ou interrompu','warn'
    elif ready and report.get('mode')=='diagnostic':label,kind='Diagnostic réussi','ok'
    else:label,kind=FAILURES.get(terminal.get('code') or terminal.get('result'),'Non confirmé'),'bad'
    http=[e for e in events if e.get('test')=='http_step']
    phases=[(PHASES.get(e.get('name'),'Étape'),e.get('duration_ms')) for e in events if e.get('test')=='phase' and e.get('state') in ('finished','stopped')]
    grid=next((e for e in reversed(events) if e.get('test')=='grid_slots'),{})
    slots=grid.get('slots',[])
    free=sum(1 for s in slots if s.get('state')=='free')
    after_open=None
    opened=next((e for e in events if e.get('test')=='opening_reached'),None)
    if opened and type(opened.get('elapsed_ms')) in (int,float) and type(report.get('duration_ms')) in (int,float):
        finish=result.get('elapsed_ms') if result.get('result')=='confirmed' else report['duration_ms']
        if type(finish) in (int,float):after_open=max(0,finish-opened['elapsed_ms']+max(0,opened.get('delay_ms',0)))
    manual=next((e for e in events if e.get('test')=='manual_test'),None)
    execution=('Test réel' if manual.get('real') else 'Test diagnostic') if manual is not None else ('Planifié' if report.get('mode')=='schedule' else 'Diagnostic')
    return {'execution':execution,'label':label,'kind':kind,'manual':any(e.get('test')=='manual_test' for e in events),'target':started.get('target_date'),'seat':started.get('seat_id'),'start':started.get('start'),'end':started.get('end'),'time':report.get('time'),'duration':report.get('duration_ms'),'after_open':after_open,'http':len(http),'phases':phases,'free':free,'total':len(slots),'slots':slots}

def line(key,val):return f'<div class="line"><span>{safe(key)}</span><strong>{safe(val)}</strong></div>'
def tag(label,kind=''):return f'<span class="tag {kind}">{safe(label)}</span>'
def dashboard(root,status,csrf=None,notice=None):
    reports=[]
    for p in sorted((root/'reports').glob('*.json'),reverse=True):
        if valid_report_name(p.name):
            report=read_report(p)
            if report is not None:
                try:reports.append((p.name,summarize(report)))
                except (TypeError,ValueError,KeyError,AttributeError):continue
    latest=reports[0][1] if reports else None
    mode=status.get('mode','invalid');plans=status.get('plans',[])
    parts=['<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Bookit Auto</title><style>'+CSS+'</style><main><div class="top"><div><h1>Bookit Auto ULiège</h1><div class="sub">Version '+safe(status.get('version'))+' · Europe/Brussels · Interface locale privée</div></div><a class="btn" href="./">Actualiser</a></div>']
    if notice:parts.append('<section class="card">'+tag(notice,'warn')+'</section>')
    parts.append('<div class="grid"><section class="card"><h2>Mode de fonctionnement</h2><div class="big">'+safe(MODES.get(mode,'Inconnu'))+'</div>'+line('Place',status.get('seat_id'))+line('Déclenchement',status.get('trigger'))+line('Anticipation','J+'+str(status.get('offset','—')))+'<p class="sub">Modifie le lien de la place et les horaires dans Configuration HAOS. La zone et la bibliothèque sont détectées automatiquement.</p></section>')
    parts.append('<section class="card"><h2>Prochaine réservation</h2>')
    if plans:
        p=plans[0];parts.append('<div class="big">'+safe(date_label(p['target']))+'</div>'+line('Créneau',p['start']+' – '+p['end'])+line('Ouverture',date_label(p['opening']))+'<p class="sub">Préparation 30 secondes avant.</p>')
    else:parts.append('<p>Aucune réservation planifiée actuellement.</p>')
    parts.append('</section></div><section class="card"><h2>Jours et horaires</h2><div class="days">'+''.join(f'<span class="day {"chosen" if i+1 in status.get("days",[]) else ""}">{d}</span>' for i,d in enumerate(DAYS))+'</div>')
    for k,label in [('week','Lundi – vendredi'),('saturday','Samedi'),('sunday','Dimanche')]:
        parts.append(line(label,' – '.join(status.get('profiles',{}).get(k,['—','—']))))
    parts.append('</section>')
    if csrf and status.get('manual_enabled'):
        day=str(status.get('now',''))[:10]
        seat='https://bookit.lib.uliege.be/seat/'+str(status.get('seat_id',''))
        parts.append('<section class="card"><h2>Test manuel immédiat</h2><p class="sub">Indépendant du planning. Vérifie que le créneau est libre et autorisé. Une réservation réelle est à annuler via Bookit ou son e-mail après le test. Le verrou de date est partagé avec le planning ; choisir une autre date que celle réservée automatiquement.</p>')
        if status.get('busy'):parts.append('<p>'+tag('Une opération est en cours','warn')+'</p>')
        else:
            parts.append('<form method="post" action="manual"><input type="hidden" name="csrf" value="'+safe(csrf)+'"><label>Lien de la place<input name="seat" required value="'+safe(seat)+'"></label><div class="grid"><label>Date<input type="date" name="date" required value="'+safe(day)+'" min="'+safe(day)+'"></label><label>Début<input type="time" name="start" required></label><label>Fin<input type="time" name="end" required></label></div><p><label>Pour une réservation réelle, saisir RESERVER<input name="confirm" autocomplete="off" placeholder="RESERVER"></label></p><button class="btn" name="action" value="diagnostic">Diagnostic sans confirmation</button><button class="btn primary" name="action" value="real">Réserver réellement</button></form>')
        parts.append('</section>')
    parts.append('<section class="card"><h2>Dernière exécution</h2>')
    if latest:
        v=latest;parts.append(tag(v['label'],v['kind'])+line('Type',v['execution'])+line('Date du rapport',date_label(v['time']))+line('Date réservée',date_label(v['target']))+line('Place',v['seat'])+line('Créneau',f"{v['start'] or '—'} – {v['end'] or '—'}")+line('Durée totale',duration(v['duration']))+line('Ouverture → confirmation / fin',duration(v['after_open']))+line('Réponses HTTP',v['http'])+line('Créneaux libres / vus',f"{v['free']} / {v['total']}")+'<p><a class="btn primary" href="last-report.json">Télécharger le dernier JSON</a></p>')
        if v['phases']:
            parts.append('<h2>Chronométrage des étapes</h2>'+''.join(line(name,duration(ms)) for name,ms in v['phases']))
        if v['slots']:
            parts.append('<details><summary>Dernière grille de disponibilités</summary><div class="scroll"><table><thead><tr><th>Début</th><th>Fin</th><th>État</th></tr></thead><tbody>')
            for s in v['slots'][:96]:
                state=s.get('state');label,kind={'free':('Libre','ok'),'reserved':('Réservé','bad'),'pending':('En attente','warn')}.get(state,('Inconnu','warn'))
                parts.append('<tr><td>'+safe(str(s.get('start',''))[11:16])+'</td><td>'+safe(str(s.get('end',''))[11:16])+'</td><td>'+tag(label,kind)+'</td></tr>')
            parts.append('</tbody></table></div></details>')
    else:parts.append('<p>Aucun diagnostic pour le moment.</p>')
    parts.append('</section><section class="card"><h2>Prochaines dates sélectionnées</h2>')
    if plans:
        parts.append('<div class="scroll"><table><thead><tr><th>Jour réservé</th><th>Créneau</th><th>Ouverture</th></tr></thead><tbody>')
        for p in plans:parts.append('<tr><td>'+safe(date_label(p['target']))+'</td><td>'+safe(p['start']+' – '+p['end'])+'</td><td>'+safe(date_label(p['opening']))+'</td></tr>')
        parts.append('</tbody></table></div>')
    else:parts.append('<p>Aucune date à venir en mode actuel.</p>')
    parts.append('</section><section class="card"><h2>Historique des rapports</h2><div class="scroll"><table><thead><tr><th>Exécution</th><th>Type</th><th>Résultat</th><th>Durée</th><th>Rapport</th></tr></thead><tbody>')
    for name,v in reports:parts.append('<tr><td>'+safe(date_label(v['time']))+'</td><td>'+safe(v['execution'])+'</td><td>'+tag(v['label'],v['kind'])+'</td><td>'+safe(duration(v['duration']))+'</td><td><a href="reports/'+safe(name)+'">JSON</a></td></tr>')
    parts.append('</tbody></table></div></section><p class="foot">Rapports locaux sans mot de passe, cookies ni jetons. Aucun envoi automatique. Aucune confirmation répétée automatiquement ; en cas de résultat incertain, vérifier Bookit.</p></main></html>')
    return ''.join(parts).encode('utf-8')

def handler(root,status_provider=lambda:{},manual_submit=None):
    root=Path(root);csrf=secrets.token_urlsafe(32)
    messages={'started':'Test lancé. Actualise le tableau de bord pour voir le rapport.','busy':'Une opération est déjà en cours.','schedule_near':'Une réservation planifiée approche : test manuel désactivé.','duplicate_guard':'Une confirmation a déjà été tentée pour cette date. Vérifie Bookit.','credentials_required':'Configure les identifiants dans HAOS.','invalid_request':'Vérifie la date, les heures, le lien et la confirmation RESERVER.','local_error':'Le test n’a pas pu démarrer.'}
    class Reports(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def reply(self,status,data,ctype,filename=None):
            self.send_response(status);self.send_header('Content-Type',ctype)
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'; form-action 'self'; base-uri 'none'")
            if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
            self.end_headers();self.wfile.write(data)
        def do_POST(self):
            if self.client_address[0]!='172.30.32.2' or urlsplit(self.path).path!='/manual' or manual_submit is None:
                self.reply(403,b'Forbidden','text/plain');return
            try:
                if self.headers.get('Content-Type','').split(';')[0]!='application/x-www-form-urlencoded':raise ValueError()
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=4096:raise ValueError()
                self.connection.settimeout(5)
                form=parse_qs(self.rfile.read(n).decode('utf-8'),keep_blank_values=True,max_num_fields=8)
                if len(form.get('csrf',[]))!=1 or not hmac.compare_digest(form['csrf'][0].encode('utf-8'),csrf.encode('ascii')):
                    self.reply(403,b'Forbidden','text/plain');return
                result=manual_submit(form)
            except (ValueError,UnicodeError,OSError):
                self.reply(400,b'Invalid request','text/plain');return

            # POST/redirect/GET: refreshing the dashboard does not replay the test.
            self.send_response(303)
            self.send_header('Location','./?notice='+(result if result in messages else 'local_error'))
            self.send_header('Cache-Control','no-store');self.send_header('Content-Length','0');self.end_headers()
        def do_GET(self):
            if self.client_address[0]!='172.30.32.2':
                self.reply(403,b'Forbidden','text/plain');return
            path=urlsplit(self.path).path
            if path in ('','/'):
                notice=parse_qs(urlsplit(self.path).query).get('notice',[''])[0]
                self.reply(200,dashboard(root,status_provider(),csrf if manual_submit else None,messages.get(notice)),'text/html; charset=utf-8');return
            if path=='/last-report.json':p=root/'last-report.json'
            elif path.startswith('/reports/') and valid_report_name(path[len('/reports/'):]):p=root/'reports'/path[len('/reports/'):]
            else:self.reply(404,b'Not found','text/plain');return
            if p.is_symlink():self.reply(404,b'Not found','text/plain');return
            try:data=p.read_bytes()
            except OSError:self.reply(404,b'Not found','text/plain');return
            self.reply(200,data,'application/json; charset=utf-8',p.name)
    return Reports

def start(root,status_provider=lambda:{},manual_submit=None):
    server=ThreadingHTTPServer(('0.0.0.0',8099),handler(root,status_provider,manual_submit))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server

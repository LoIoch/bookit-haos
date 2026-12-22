"""Private dashboard and explicit manual booking via Supervisor ingress."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from html import escape
from datetime import datetime, timedelta
import json, re, threading, secrets, hmac, zipfile
import booking_history, checkin

NAME=re.compile(r'[0-9]{8}T[0-9]{6}-[a-f0-9]{8}\.json')
DAYS=('Lun','Mar','Mer','Jeu','Ven','Sam','Dim')
MODES={'idle':'En pause','diagnostic':'Diagnostic (sans confirmation)','schedule':'Automatique','invalid':'Configuration invalide'}
PHASES={'authentication':'Connexion ULiège','warmup':'Préparation HTTP','wait_opening':'Attente de l’ouverture','grid':'Disponibilités','cart':'Panier','bookit_sso':'Connexion Bookit','checkout':'Confirmation'}
FAILURES={'seat_metadata_unresolved':'Place non reconnue — vérifier le lien','manual_start_passed':'Heure limite du créneau dépassée','seat_metadata_ambiguous':'Identification de la place ambiguë','unavailable':'Aucune disponibilité','requested_interval_unavailable':'Créneau indisponible','opening_window_missed':'Fenêtre d’ouverture dépassée','booking_limit':'Limite de réservation','server_refused':'Demande refusée par Bookit','consent_declined':'Consentement requis','sso_not_reused':'Session SSO expirée','auth_page':'Authentification interactive nécessaire','http_error':'Erreur HTTP','unexpected_structure':'Réponse Bookit inattendue','not_confirmed':'Connexion non confirmée','duplicate_guard':'Date déjà soumise','error':'Erreur réseau','invalid':'Configuration invalide','stopped':'Erreur locale'}
FAILURES.update({
    'outside_hours':'Horaires demandés hors des créneaux proposés',
    'invalid_timestamp':'Horodatage serveur inattendu',
    'grid_missing_slots':'Grille sans liste de créneaux',
    'grid_invalid_slot':'Créneau serveur mal formé',
    'server_retry_after':'Le serveur demande d’attendre (Retry-After)',
    'network_timeout':'Délai réseau dépassé',
    'network_error':'Erreur réseau',
    'timeout':'Délai réseau dépassé',
    'opening_not_yet_visible':'Disponibilité pas encore visible à l’ouverture',
    'invalid_json':'Réponse JSON absente ou illisible',
    'invalid_json_structure':'Structure JSON non reconnue',
    'cart_missing_fields':'Panier : champs obligatoires manquants',
    'cart_invalid_bookings':'Panier : nombre ou structure de réservations inattendu',
    'cart_seat_mismatch':'Panier : place ou implantation modifiée par le serveur',
    'cart_start_mismatch':'Panier : début modifié par le serveur',
    'cart_end_mismatch':'Panier : fin modifiée par le serveur',
    'cart_invalid_duration_options':'Panier : options de durée non reconnues',
    'cart_duration_unavailable':'Panier : fin demandée non autorisée',
})
CYCLE_LABELS={
    'confirmed':'Réservation confirmée','submission_unknown':'Confirmation incertaine — vérifier Bookit',
    'occupied':'Créneau demandé indisponible sur les places vérifiées','outside_hours':'Horaires demandés hors des créneaux proposés','hold_unverified':'Blocage temporaire possible de notre propre panier — origine non vérifiée','pending':'Créneau temporairement en attente',
    'availability_unverified':'Disponibilités non vérifiables ou créneau incomplet',
    'temporary_error':'Incident temporaire','worker_interrupted':'Processus interrompu avant résultat',
    'opening_window_missed':'Fenêtre initiale dépassée','retry_exhausted':'Reprises épuisées — réservation non confirmée',
    'expired':'Délai de reprise dépassé','refused':'Refus ou limitation Bookit',
    'dispatch_missed':'Tentative non lancée — fenêtre dépassée',
    'auth_required':'Authentification à vérifier','unsafe_response':'Réponse non reconnue — vérification requise',
    'configuration_changed':'Planning modifié ou mis en pause','local_error':'Erreur locale',
    'storage_error':'Stockage indisponible — aucune nouvelle soumission',
    'unavailable':'Réservation non confirmée','cancelled':'Tentative annulée',
}
CSS=Path(__file__).with_name('dashboard.css').read_text(encoding='utf-8')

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

def write_all_reports(store, output):
    """Export only validated historical reports, across every configured account."""
    manifest={'accounts':[]}
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        for account in store.list():
            ident=account['id']
            root=store.root_for(ident)
            directory=root/'reports'
            prefix='owner/reports' if ident=='owner' else 'accounts/'+ident+'/reports'
            entry={'id':ident,'directory':prefix,'reports':0,'skipped':[]}
            manifest['accounts'].append(entry)
            # Never follow a redirected directory into account/session data.
            if directory.is_symlink() or root.is_symlink() or (ident!='owner' and root.parent.is_symlink()):
                entry['directory_skipped']=True
                continue
            for path in sorted(directory.glob('*.json')):
                if not valid_report_name(path.name):continue
                report=read_report(path)
                if report is None:
                    entry['skipped'].append(path.name)
                    continue
                # Serialize the validated snapshot rather than reopening the file;
                # a live run or retention cleanup can replace/remove it concurrently.
                archive.writestr(prefix+'/'+path.name,json.dumps(report,ensure_ascii=False,indent=2))
                entry['reports']+=1
        audit=store.mail_audit_rows()
        if audit:
            archive.writestr('mail-audit.json',json.dumps(audit,ensure_ascii=False,indent=2))
            manifest['mail_audit']='mail-audit.json'
        archive.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))

def summarize(report):
    events=report.get('events',[])
    started=next((e for e in events if e.get('test')=='run_started'),{})
    result=next((e for e in reversed(events) if e.get('test')=='booking_result'),{})
    submitted=any(e.get('test')=='booking_confirmation' and e.get('result')=='sending_once' for e in events)
    ready=any(e.get('test')=='bookit_checkout_ready' and e.get('result')=='success' for e in events)
    terminal=next((e for e in reversed(events) if e.get('test') in ('booking','bookit_stop','auth_stop','network','configuration','local_error','booking_confirmation')), {})
    if result.get('result')=='confirmed':label,kind='Réservation confirmée','ok'
    elif result.get('result')=='refused':label,kind='Refus ou limitation Bookit','bad'
    elif submitted or result.get('result')=='unknown':label,kind='Résultat incertain — vérifier Bookit','warn'
    elif not report.get('complete'):label,kind='En cours ou interrompu','warn'
    elif ready and report.get('mode')=='diagnostic':label,kind='Diagnostic réussi','ok'
    else:label,kind=FAILURES.get(terminal.get('code') or terminal.get('result'),'Non confirmé'),'bad'
    if report.get('mode')=='watch':
        scan=next((e for e in events if e.get('test')=='watch_scan'),{})
        label={'found':'Créneau repéré (surveillance)','no_match':'Surveillance : aucun créneau compatible','unknown':'Surveillance : disponibilité non vérifiée','server_refused':'Surveillance : refus / limitation Bookit'}.get(scan.get('result'),'Surveillance')
        if scan.get('result')=='partial':label='Surveillance : vérification partielle'
        if scan and scan.get('passes'):label+=' · '+str(scan['passes'])+' passage(s)'
        kind='warn' if scan.get('result') in ('unknown','server_refused','partial') else 'ok'
        lifecycle=next((e for e in events if e.get('test')=='watch_lifecycle'),{})
        if lifecycle:
            label='Surveillance : '+{'created':'programmation enregistrée','updated':'modification enregistrée','deleted':'supprimée du calendrier (historique conservé)','finished':'terminée','migrated':'horaire migré','deferred':'reportée','interrupted':'vérification interrompue'}.get(lifecycle.get('event'),'état enregistré')
            if lifecycle.get('event')=='finished':label+=' · '+CYCLE_LABELS.get(lifecycle.get('reason'),lifecycle.get('reason',''))
            kind='warn' if lifecycle.get('event') in ('interrupted','deferred') or lifecycle.get('reason') in ('server_refused','submission_unknown','storage_error') else 'ok' 
    if report.get('mode')=='cancellation':
        from reservation_actions import OUTCOMES
        cancellation=next((e for e in reversed(events) if e.get('test')=='cancel_result'),{})
        state=cancellation.get('result')
        label=OUTCOMES.get(state,'Annulation interrompue — vérifier Bookit')
        kind='ok' if state=='confirmed' else 'warn' if state in ('unknown','sending',None) else 'bad'
    if report.get('mode')=='checkout':
        from checkout import OUTCOMES
        check_out=next((e for e in reversed(events) if e.get('test')=='checkout_result'),{})
        state=check_out.get('result')
        label=OUTCOMES.get(state,'Check-out interrompu — vérifier Bookit')
        kind='ok' if state=='confirmed' else 'warn' if state in ('unknown','sending',None) else 'bad'
    cycle=next((e for e in reversed(events) if e.get('test')=='cycle_result'),{})
    run=next((e for e in events if e.get('test')=='recovery_cycle'),{})
    if cycle:
        cause=CYCLE_LABELS.get(cycle.get('reason'),'Non confirmé')
        if cycle.get('state')=='waiting':label,kind='Nouvelle tentative prévue · '+cause,'warn'
        elif cycle.get('reason')=='confirmed':label,kind='Réservation confirmée','ok'
        elif cycle.get('reason')=='submission_unknown':label,kind=cause,'warn'
        elif cycle.get('state')=='finished':label,kind=cause,'bad'
        if cycle.get('last_reason'):label+=' · '+CYCLE_LABELS.get(cycle['last_reason'],'Incident')
    if result.get('result')=='refused' and result.get('reason')=='overlapping_reservation':label,kind='Refus Bookit : réservation simultanée (créneau chevauchant)','bad'
    incidents=[]
    if run.get('cycle',1)>1:incidents.append('Reprise n°'+str(run['cycle']-1)+' (tentative '+str(run['cycle'])+')'+' · '+CYCLE_LABELS.get(run.get('previous_reason'),'Incident précédent'))
    if any(e.get('test')=='worker_interrupted' for e in events):incidents.append('Processus interrompu — rapport précédent potentiellement incomplet')
    missed=next((e for e in events if e.get('test')=='worker_dispatch_missed'),None)
    if missed:incidents.append({'account_busy':'Compte occupé','worker_capacity':'Tous les travailleurs occupés','internal_conflict':'Conflit local de places','duplicate_primary':'Place principale déjà affectée à un autre compte'}.get(missed.get('reason'),'Cause de non-lancement inconnue'))
    for event in events:
        if event.get('test') not in ('preparation_incident','grid_retry'):continue
        code=event.get('code') or event.get('reason')
        details=FAILURES.get(code,'Réponse inattendue')
        if type(event.get('http_status')) is int:details+=' (HTTP '+str(event['http_status'])+')'
        stage=event.get('cart_step') or event.get('stage')
        if stage in ('grid','add','update','duration','cart'):details+=' · '+{'grid':'grille','add':'ajout au panier','update':'mise à jour du panier','duration':'durée','cart':'panier'}[stage]
        incidents.append(details)
    # Earlier betas have no preparation_incident but may explicitly log a terminal error.
    # A normal negative answer to an on-demand availability request is not a
    # technical incident. Keep the report, including the actual outcome.
    manual_now=any(e.get('test')=='immediate_booking' and e.get('source') in (None,'manual') for e in events)
    if cycle.get('state')=='finished' and not incidents and not submitted and (
        cycle.get('reason') in ('cancelled','configuration_changed') or
        (manual_now and cycle.get('reason')=='occupied')):
        kind='neutral'
    if kind not in ('ok','neutral') and not incidents:incidents.append(label)
    if kind=='ok' and incidents:label+=' · avec incident'
    http=[e for e in events if e.get('test') in ('http_step','cancel_http','checkout_http')]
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
    execution='Check-out' if report.get('mode')=='checkout' else 'Annulation' if report.get('mode')=='cancellation' else 'Surveillance des disponibilités' if report.get('mode')=='watch' else 'Réservation après surveillance' if any(e.get('test')=='immediate_booking' and e.get('source')=='availability_watch' for e in events) else 'Réservation immédiate' if any(e.get('test')=='immediate_booking' for e in events) else ('Test réel' if manual.get('real') else 'Test diagnostic') if manual is not None else ('Planifié' if report.get('mode')=='schedule' else 'Diagnostic')
    chosen=next((e for e in reversed(events) if e.get('test')=='selected_slot'),{})
    adjustment=next((e for e in reversed(events) if e.get('test')=='interval_adjusted'
        and all(e.get(k)==chosen.get(k) for k in ('seat_id','date','start','end'))),None)
    if adjustment and kind=='ok' and (result.get('result')=='confirmed' or cycle.get('reason')=='confirmed'):
        label+=' · horaire ajusté'

    return {'execution':execution,'adjustment':adjustment,'label':label,'kind':kind,'manual':any(e.get('test')=='manual_test' for e in events),'target':started.get('target_date'),'seat':chosen.get('seat_id',started.get('seat_id')),'start':chosen.get('start',started.get('start')),'end':chosen.get('end',started.get('end')),'time':report.get('time'),'duration':report.get('duration_ms'),'after_open':after_open,'http':len(http),'http_ms':sum(e.get('http_elapsed_ms',e.get('duration_ms',0)) for e in http if type(e.get('http_elapsed_ms',e.get('duration_ms'))) in (int,float) and e.get('http_elapsed_ms',e.get('duration_ms',0))>=0),'checkpoint_ms':report.get('checkpoint_ms'),'phases':phases,'free':free,'total':len(slots),'slots':slots,'incidents':incidents,'retries':sum(1 for e in events if e.get('test') in ('preparation_retry','grid_retry'))+max(0,run.get('cycle',1)-1)}

def _incident_directory(root):
    directory=root/'incidents'
    if directory.is_symlink() or (root/'reports').is_symlink():raise ValueError('incident_directory')
    return directory

def dismissed(root,name):
    if not valid_report_name(name):return False
    directory=_incident_directory(root)/'dismissed'
    if directory.is_symlink():return False
    path=directory/name
    return not path.is_symlink() and path.is_file()

def dismiss_incident(root,name):
    from persistence import atomic
    if not valid_report_name(name):raise ValueError('report')
    directory=_incident_directory(root)
    if (directory/'dismissed').is_symlink():raise ValueError('incident_directory')
    if dismissed(root,name):return
    if not (directory/name).is_file() or (directory/name).is_symlink():raise ValueError('incident_missing')
    if not (root/'reports'/name).is_file():raise ValueError('incident_missing')
    atomic(directory/'dismissed'/name,b'1')

def dismiss_all_incidents(root):
    directory=_incident_directory(root)
    for p in directory.glob('*.json'):
        if not valid_report_name(p.name) or p.is_symlink() or not (root/'reports'/p.name).is_file():continue
        try:dismiss_incident(root,p.name)
        except ValueError as exc:
            if str(exc)!='incident_missing':raise

def prune_incident(root,name):
    if not valid_report_name(name):return
    directory=_incident_directory(root)
    (directory/name).unlink(missing_ok=True)
    if not (directory/'dismissed').is_symlink():
        (directory/'dismissed'/name).unlink(missing_ok=True)

def record_incident(root,name,report):
    """Small derived summary for Accueil; written after the actual operation."""
    if not valid_report_name(name):return
    directory=_incident_directory(root)
    s=summarize(report)
    if report.get('mode') not in ('schedule','checkout') or not s['incidents']:
        (directory/name).unlink(missing_ok=True)
        return
    from persistence import atomic
    compact={k:s[k] for k in ('label','kind','target','time','incidents','retries')}
    atomic(directory/name,json.dumps(compact,ensure_ascii=False).encode())

def initialize_incidents(root):
    """Reclassify old derived alerts; preserve original reports and dismissals."""
    from persistence import atomic
    directory=_incident_directory(root)
    marker=directory/'.indexed-v2'
    if marker.exists():return
    paths=set(sorted((root/'reports').glob('*.json'),reverse=True)[:12])
    paths.update(root/'reports'/p.name for p in directory.glob('*.json') if valid_report_name(p.name))
    for p in paths:
        if not valid_report_name(p.name):continue
        report=read_report(p)
        if report is None:continue
        try:record_incident(root,p.name,report)
        except (ValueError,TypeError,KeyError,AttributeError):continue
    atomic(marker,b'1')

def read_incidents(root,cutoff):
    """Never parse large API payloads while opening the dashboard."""
    if (root/'incidents').is_symlink() or (root/'reports').is_symlink():return
    for p in sorted((root/'incidents').glob('*.json'),reverse=True):
        if not valid_report_name(p.name) or p.name[:8]<cutoff or dismissed(root,p.name):continue
        if not (root/'reports'/p.name).is_file():continue
        try:
            if p.is_symlink() or p.stat().st_size>32768:continue
            summary=json.loads(p.read_text())
            if not isinstance(summary,dict) or not isinstance(summary.get('incidents'),list) or not summary['incidents']:continue
            if not all(isinstance(s,str) for s in summary['incidents']):continue
            if not all(k in summary for k in ('label','target','time','retries')):continue
            yield p.name,summary
        except (OSError,ValueError,TypeError):continue

def line(key,val):return f'<div class="line"><span>{safe(key)}</span><strong>{safe(val)}</strong></div>'
def tag(label,kind=''):return f'<span class="tag {kind}">{safe(label)}</span>'
LOCATION_LABELS={'location_fixed_ready':'Coordonnées fixes valides (présence non mesurée)','location_ready':'Position GPS récente dans la zone CHU','location_not_configured':'Appareil non configuré','location_not_checked':'Position non vérifiée','location_unavailable':'Appareil indisponible','location_api_unavailable':'API Home Assistant indisponible','location_not_gps':'Source non GPS','location_stale':'Position trop ancienne','location_inaccurate':'Position trop imprécise','location_outside':'Hors zone CHU','location_invalid':'Position invalide'}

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
    history=booking_history.read(root)
    try: current=datetime.fromisoformat(status.get('now',''))
    except (TypeError,ValueError): current=datetime.now(checkin.TZ)
    if current.tzinfo is None:current=current.replace(tzinfo=checkin.TZ)
    today=current.date().isoformat()
    checkin_labels={"early":"Pas encore ouvert","expired":"Fenêtre passée","missing_code":"Code manquant","awaiting_presence":"Fenêtre ouverte — présence à vérifier","invalid":"Créneau invalide","unconfirmed":"Réservation non confirmée"}
    result_labels={'confirmed':'Confirmé','not_confirmed':'Non confirmé — vérifier Bookit','unknown':'Tentative incertaine — vérifier Bookit'}
    parts=['<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Bookit Auto</title><style>'+CSS+'</style></head><body><main><div class="top"><div><h1>Bookit Auto ULiège</h1><div class="sub">Version '+safe(status.get('version'))+' · Europe/Brussels · Interface locale privée</div></div><a class="btn" href="./">Actualiser</a></div>']
    parts.append('<nav aria-label="Navigation du tableau de bord"><a href="#planning">Planning</a><a href="#reservations">Réservations et check-in</a><a href="#diagnostics">Diagnostics</a>'+('<a href="#manual">Commandes manuelles</a>' if csrf and status.get('manual_enabled') else '')+'</nav>')
    if notice:parts.append('<section class="card" role="status">'+tag(notice,'warn')+'</section>')
    if status.get('busy'):parts.append('<p role="status">'+tag('Opération en cours — actualiser pour suivre le résultat','warn')+'</p>')
    if mode=='invalid':parts.append('<p role="alert">Configuration invalide : vérifier les options dans Home Assistant puis redémarrer.</p>')
    parts.append('<div class="grid"><section class="card" id="planning"><h2>Mode de fonctionnement</h2><div class="big">'+safe(MODES.get(mode,'Inconnu'))+'</div>'+line('Place',status.get('seat_id'))+line('Déclenchement',status.get('trigger'))+line('Anticipation','J+'+str(status.get('offset','—')))+'<p class="sub">Modifie le lien de la place et les horaires dans Configuration HAOS. La zone et la bibliothèque sont détectées automatiquement.</p></section>')
    parts.append('<section class="card"><h2>Prochaine réservation</h2>')
    if plans:
        p=plans[0];parts.append('<div class="big">'+safe(date_label(p['target']))+'</div>'+line('Créneau',p['start']+' – '+p['end'])+line('Ouverture',date_label(p['opening']))+'<p class="sub">Préparation 30 secondes avant.</p>')
    else:parts.append('<p>Aucune réservation planifiée actuellement.</p>')
    parts.append('</section><section class="card"><h2>Prochain check-in</h2>')
    next_row=next((r for r in sorted(history,key=lambda r:r['date']) if r['date']>=today and r['state']=='confirmed' and not booking_history.checkin_blocked(root,r) and checkin.eligibility(r,current) not in ('expired','invalid') and checkin.stored_state(root,r)!='confirmed'),None)
    if next_row:
        state=checkin.stored_state(root,next_row)
        parts.append('<div class="big">'+safe(date_label(next_row['date']))+'</div>'+line('Créneau',str(next_row['start'])+' – '+str(next_row['end']))+line('État',result_labels.get(state,checkin_labels[checkin.eligibility(next_row,current)]))+('<p class="sub">Portail officiel requis pour cette implantation.</p>' if not checkin.known_chu(next_row) else ''))
    else:parts.append('<p>Aucun check-in à venir dans l’historique local.</p>')
    parts.append('<p><a href="#reservations">Voir les réservations</a></p>')
    parts.append('</section></div><section class="card"><h2>Jours et horaires</h2><div class="days">'+''.join(f'<span class="day {"chosen" if i+1 in status.get("days",[]) else ""}">{d}</span>' for i,d in enumerate(DAYS))+'</div>')
    for k,label in [('week','Lundi – vendredi'),('saturday','Samedi'),('sunday','Dimanche')]:
        parts.append(line(label,' – '.join(status.get('profiles',{}).get(k,['—','—']))))
    parts.append('</section>')
    parts.append('<section class="card"><h2>Prochaines dates sélectionnées</h2>')
    if plans:
        parts.append('<div class="scroll"><table><thead><tr><th>Jour réservé</th><th>Créneau</th><th>Déclenchement</th><th>Places (ordre)</th><th>Type</th></tr></thead><tbody>')
        for p in plans:parts.append('<tr><td>'+safe(date_label(p['target']))+'</td><td>'+safe(p['start']+' – '+p['end'])+'</td><td>'+safe(date_label(p['opening']))+'</td><td>'+safe(' → '.join(map(str,p.get('seats',[]))))+'</td><td>'+safe(p.get('kind',''))+'</td></tr>')
        parts.append('</tbody></table></div>')
    else:parts.append('<p>Aucune date à venir en mode actuel.</p>')
    parts.append('</section><section class="card"><h2>Programmations ponctuelles</h2><p class="sub">Modifier scheduled_jobs dans la configuration HAOS, puis redémarrer. Les heures sont belges. Les demandes déjà exécutées restent dans leur historique.</p>')
    for j in status.get('jobs',[]):
        parts.append(line(date_label(j['at'])+' → '+date_label(j['date'])+' · '+j['start']+' – '+j['end']+' · '+ ' → '.join(map(str,j['seats'])),j['state']))
    if not status.get('jobs'):parts.append('<p>Aucune programmation ponctuelle.</p>')
    parts.append('</section><section class="card" id="reservations"><h2>Réservations enregistrées</h2><p class="sub">Historique local indépendant de la rétention des rapports. Une réservation confirmée dans le passé peut avoir été annulée sur Bookit. Code de check-in associé uniquement à cette date, à remplir depuis ton e-mail. Check-in officiel à ton arrivée : 30 minutes après le début au plus tard.</p>')
    parts.append('<h3>Source de localisation</h3>'+line('Source','Coordonnées fixes' if status.get('location_mode')=='fixed' else 'GPS Home Assistant')+line('Appareil','Non requis' if status.get('location_mode')=='fixed' else (status.get('location_entity') or 'Non configuré'))+line('Check-in automatique','Actif' if status.get('auto_checkin') and mode=='schedule' else 'En pause' if status.get('auto_checkin') else 'Désactivé')+line('Dernier diagnostic de position',LOCATION_LABELS.get(status.get('location_status'),'Non vérifiée'))+line('Vérifiée à',date_label(status.get('location_checked_at'))))
    if status.get('location_mode')=='fixed':
        parts.append('<p class="sub">Les coordonnées configurées ne mesurent pas la présence physique. Utiliser uniquement sur place et si cette méthode est autorisée.</p>')
    if csrf:
        for action,label in [('location-test','Vérifier les coordonnées fixes' if status.get('location_mode')=='fixed' else 'Vérifier la localisation HA'),('checkin-http-test','Tester le POST HTTP local')]:
            parts.append('<form method="post" action="'+action+'"><input type="hidden" name="csrf" value="'+safe(csrf)+'"><button class="btn">'+label+'</button></form>')
        parts.append('<form method="post" action="checkin-live"><input type="hidden" name="csrf" value="'+safe(csrf)+'"><label>Test réel sur place — saisir CHECKIN<input name="confirm" autocomplete="off" required></label><button class="btn">Faire le check-in réel</button></form>')
        parts.append('<p class="sub">Le test HTTP utilise un serveur local, un code fictif et les coordonnées de référence du CHU. Il ne valide aucune présence auprès de Bookit.</p>')
    mail_connections={'disabled':'Désactivé','connecting':'Connexion…','connected':'Écoute active','disconnected':'Déconnecté — reconnexion','no_token':'API Supervisor indisponible'}
    mail_results={'waiting':'En attente de confirmation','imported':'Code importé','duplicate':'Code déjà présent','conflict':'Code différent — vérifier manuellement','no_match':'Aucune réservation confirmée correspondante','seat_unverified':'Place non reconnue — vérifier manuellement','ignored':'Événement ignoré','busy':'En attente de la fin de l’opération','queue_full':'File pleine — vérifier le code manuellement','local_error':'Erreur locale'}
    mail_reasons={'wrong_folder':'Dossier différent de bookit','wrong_entry':'Autre intégration IMAP','not_initial':'Événement non initial','wrong_subject':'Objet non reconnu','invalid_event':'Événement invalide','invalid_confirmation':'Données de confirmation invalides ou hors fenêtre de dates'}
    parts.append('<h3>Import des codes par e-mail</h3>'+line('IMAP Home Assistant',mail_connections.get(status.get('mail_connection'),'Désactivé'))+line('Dernier résultat',mail_results.get(status.get('mail_result'),'—'))+line('Dernier traitement',date_label(status.get('mail_last_at')))+line('Événements IMAP reçus',status.get('mail_received',0))+line('Imports en attente (mémoire)',status.get('mail_pending',0))+line('Motif du rejet',mail_reasons.get(status.get('mail_reason'),'—'))+line('Codes importés depuis le démarrage',status.get('mail_count',0)))
    invalid=booking_history.invalid_guards(root,history)
    if invalid:
        parts.append('<p role="alert">'+tag('Historique illisible','warn')+'</p><p class="sub">Dates à vérifier sur Bookit : '+safe(', '.join(date_label(d) for d in invalid))+'</p>')
    if not history:parts.append('<p>Aucune réservation enregistrée.</p>')
    future=sorted((r for r in history if r['date']>=today),key=lambda r:r['date'])
    past=[r for r in history if r['date']<today]
    history=future+past
    past_open=False
    for r in history:
        if r['date']<today and not past_open:
            parts.append('<details><summary>Réservations passées</summary>');past_open=True
        parts.append('<article class="booking"><div class="line"><div><strong>'+safe(date_label(r['date']))+'</strong><br>'+safe(str(r['start'])+' – '+str(r['end']))+' · Place '+safe(r['seat_id'])+'</div>'+tag('Confirmée à la soumission' if r['state']=='confirmed' else 'À vérifier','ok' if r['state']=='confirmed' else 'warn')+'</div>')
        if r['state']=='confirmed':
            state=checkin.eligibility(r,current)
            result=checkin.stored_state(root,r)
            parts.append(line('Check-in',result_labels.get(result,checkin_labels[state])))
            if not checkin.known_chu(r):parts.append('<p class="sub">Implantation non vérifiée pour le check-in automatique ; utiliser le portail officiel.</p>')
            try:
                a,b=checkin.window(r);parts.append(line('Fenêtre de check-in',a.strftime('%d/%m %H:%M')+' – '+b.strftime('%d/%m %H:%M')))
            except (ValueError,KeyError,TypeError):pass
        if csrf and r['state']=='confirmed':
            parts.append('<form method="post" action="checkin-code"><input type="hidden" name="csrf" value="'+safe(csrf)+'"><input type="hidden" name="date" value="'+safe(r['date'])+'"><input type="hidden" name="booking_id" value="'+safe(booking_history.key(r))+'"><label>Code de check-in<input name="code" maxlength="32" autocomplete="off" value="'+safe(r['checkin_code'])+'"></label><button class="btn">Enregistrer</button> <a class="btn" href="https://bookit.lib.uliege.be/r/checkin" target="_blank" rel="noopener noreferrer">Check-in sur place</a></form>')
            parts.append('<form method="post" action="checkin-sim"><input type="hidden" name="csrf" value="'+safe(csrf)+'"><input type="hidden" name="date" value="'+safe(r['date'])+'"><button class="btn">Simuler au début du créneau (hors ligne)</button></form><p class="sub">La simulation ne contacte pas Bookit et ne confirme pas ta présence.</p>')
        parts.append('</article>')
    if past_open:parts.append('</details>')
    parts.append('</section>')
    if csrf and status.get('manual_enabled'):
        day=today;max_day=(current.date()+timedelta(days=4)).isoformat()
        seat='https://bookit.lib.uliege.be/seat/'+str(status.get('seat_id',''))
        parts.append('<section class="card" id="manual"><h2>Test manuel immédiat</h2><p class="sub">Indépendant du planning. Vérifie que le créneau est libre et autorisé. N’effectue une réservation réelle que pour un créneau dont tu as besoin. Une nouvelle demande ne supprime pas une réservation existante.</p>')
        if status.get('busy'):parts.append('<p>'+tag('Une opération est en cours','warn')+'</p>')
        else:
            parts.append('<form method="post" action="manual"><input type="hidden" name="csrf" value="'+safe(csrf)+'"><label>Lien de la place<input name="seat" required value="'+safe(seat)+'"></label><div class="grid"><label>Date<input type="date" name="date" required value="'+safe(day)+'" min="'+safe(day)+'" max="'+safe(max_day)+'"></label><label>Début<input type="time" name="start" required></label><label>Fin<input type="time" name="end" required></label></div><p><label>Pour une réservation réelle, saisir RESERVER<input name="confirm" autocomplete="off" placeholder="RESERVER"></label></p><button class="btn" name="action" value="diagnostic">Diagnostic sans confirmation</button><button class="btn danger" name="action" value="real">Réserver réellement</button></form>')
        parts.append('</section>')
    parts.append('<section class="card" id="diagnostics"><h2>Dernière exécution</h2>')
    if latest:
        v=latest;parts.append(tag(v['label'],v['kind'])+line('Type',v['execution'])+line('Date du rapport',date_label(v['time']))+line('Date demandée',date_label(v['target']))+line('Place',v['seat'])+line('Créneau',f"{v['start'] or '—'} – {v['end'] or '—'}")+line('Durée totale',duration(v['duration']))+line('Ouverture → confirmation / fin',duration(v['after_open']))+line('Réponses HTTP',v['http'])+line('HTTP cumulé (en-têtes)',duration(v['http_ms']))+line('Journalisation avant dernier point de sauvegarde',duration(v['checkpoint_ms']))+line('Créneaux libres / vus',f"{v['free']} / {v['total']}")+'<p><a class="btn primary" href="last-report.json">Télécharger le dernier JSON</a></p>')
        if v['phases']:
            parts.append('<h2>Chronométrage des étapes</h2>'+''.join(line(name,duration(ms)) for name,ms in v['phases']))
        if v['slots']:
            parts.append('<details><summary>Dernière grille de disponibilités</summary><div class="scroll"><table><thead><tr><th>Début</th><th>Fin</th><th>État</th></tr></thead><tbody>')
            for s in v['slots'][:96]:
                state=s.get('state');label,kind={'free':('Libre','ok'),'reserved':('Réservé','bad'),'pending':('En attente','warn')}.get(state,('Inconnu','warn'))
                parts.append('<tr><td>'+safe(str(s.get('start',''))[11:16])+'</td><td>'+safe(str(s.get('end',''))[11:16])+'</td><td>'+tag(label,kind)+'</td></tr>')
            parts.append('</tbody></table></div></details>')
    else:parts.append('<p>Aucun diagnostic pour le moment.</p>')
    parts.append('</section>')
    parts.append('<section class="card"><details><summary>Historique des rapports</summary><div class="scroll"><table><thead><tr><th>Exécution</th><th>Type</th><th>Résultat</th><th>Durée</th><th>Rapport</th></tr></thead><tbody>')
    for name,v in reports:parts.append('<tr><td>'+safe(date_label(v['time']))+'</td><td>'+safe(v['execution'])+'</td><td>'+tag(v['label'],v['kind'])+'</td><td>'+safe(duration(v['duration']))+'</td><td><a href="reports/'+safe(name)+'">JSON</a></td></tr>')
    parts.append('</tbody></table></div></details></section><p class="foot">Rapports locaux sans mot de passe, cookies ni jetons. Aucun envoi automatique. Aucune confirmation répétée automatiquement ; en cas de résultat incertain, vérifier Bookit.</p></main></body></html>')
    return ''.join(parts).encode('utf-8')

def handler(root,status_provider=lambda:{},manual_submit=None,location_test=None,live_checkin=None,save_code=None):
    root=Path(root);csrf=secrets.token_urlsafe(32)
    messages={**LOCATION_LABELS,'checkin_http_ok':'POST HTTP local réussi — réponse de succès reconnue, aucune réservation modifiée.','checkin_http_failed':'Échec du test HTTP local.','checkin_live_confirmed':'Check-in réel confirmé par Bookit.','checkin_live_not_confirmed':'Check-in non confirmé — vérifier Bookit.','checkin_live_unknown':'Résultat réel incertain — vérifier Bookit, ne pas relancer.','checkin_live_no_due_checkin':'Aucune réservation CHU confirmée avec code et fenêtre ouverte, ou tentative déjà enregistrée.','checkin_live_already_attempted':'Tentative déjà enregistrée.','checkin_sim_ok':'Simulation réussie : réponse de succès fictive reconnue. Aucun check-in réel envoyé.','checkin_sim_missing_code':'Simulation : enregistrer le code de cette réservation.','checkin_sim_invalid':'Simulation : créneau ou réponse non reconnu.','code_saved':'Code enregistré localement.','started':'Test lancé. Actualise le tableau de bord pour voir le rapport.','busy':'Une opération est déjà en cours.','schedule_near':'Une réservation planifiée approche : test manuel désactivé.','duplicate_guard':'Une confirmation a déjà été tentée pour cette date. Vérifie Bookit.','credentials_required':'Configure les identifiants dans HAOS.','invalid_request':'Vérifie la date, les heures, le lien et la confirmation RESERVER.','local_error':'Le test n’a pas pu démarrer.'}
    class Reports(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def reply(self,status,data,ctype,filename=None):
            self.send_response(status);self.send_header('Content-Type',ctype)
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'; form-action 'self'; base-uri 'none'")
            if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
            self.end_headers();self.wfile.write(data)
        def do_POST(self):
            path=urlsplit(self.path).path
            if self.client_address[0]!='172.30.32.2' or path not in ('/manual','/checkin-code','/checkin-sim','/checkin-http-test','/location-test','/checkin-live') or manual_submit is None:
                self.reply(403,b'Forbidden','text/plain');return
            try:
                if self.headers.get('Content-Type','').split(';')[0]!='application/x-www-form-urlencoded':raise ValueError()
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=4096:raise ValueError()
                self.connection.settimeout(5)
                form=parse_qs(self.rfile.read(n).decode('utf-8'),keep_blank_values=True,max_num_fields=8)
                if len(form.get('csrf',[]))!=1 or not hmac.compare_digest(form['csrf'][0].encode('utf-8'),csrf.encode('ascii')):
                    self.reply(403,b'Forbidden','text/plain');return
                if path in ('/checkin-http-test','/location-test'):
                    if set(form)!={'csrf'}:raise ValueError('invalid_form')
                    result=checkin.test_http() if path=='/checkin-http-test' else location_test() if location_test else 'location_not_configured'
                elif path=='/checkin-live':
                    if set(form)!={'csrf','confirm'} or form['confirm']!=['CHECKIN']:raise ValueError('invalid_form')
                    result=live_checkin() if live_checkin else 'location_not_configured'
                else:result=(save_code(form) if save_code else booking_history.set_code(root,form)) if path=='/checkin-code' else checkin.simulate(root,form) if path=='/checkin-sim' else manual_submit(form)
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
            if read_report(p) is None:self.reply(404,b'Not found','text/plain');return
            try:data=p.read_bytes()
            except OSError:self.reply(404,b'Not found','text/plain');return
            self.reply(200,data,'application/json; charset=utf-8',p.name)
    return Reports

def start(root,status_provider=lambda:{},manual_submit=None,location_test=None,live_checkin=None,save_code=None):
    server=ThreadingHTTPServer(('0.0.0.0',8099),handler(root,status_provider,manual_submit,location_test,live_checkin,save_code))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server

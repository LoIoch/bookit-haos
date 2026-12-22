"""Server-rendered admin UI, scoped to Supervisor Ingress. No public port or frontend secrets."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit,parse_qs,urlencode
from html import escape
from datetime import datetime,date,timedelta
from pathlib import Path
import hmac,secrets,sqlite3,json,re,shutil,tempfile,threading
import checkout,reservation_actions,accounts,haos,booking_history,checkin,report_web,configuration,libraries,mail_import,calendar_v1,job_plan,recovery,watch_v1,seat_resolver
from persistence import exists

CSS=Path(__file__).with_name('dashboard_v1.css').read_text()
DAYS=('Lundi','Mardi','Mercredi','Jeudi','Vendredi','Samedi','Dimanche')

def e(v):return escape(str(v if v is not None else ''),quote=True)
def seat_label(r):return mail_import.KNOWN.get(r['seat_id'],str(r['seat_id'])) if r.get('lid') in (None,878) else str(r['seat_id'])
def booking_label(root,row):
    state=booking_history.checkout_state(root,row)
    if state=='confirmed':return 'Libérée (check-out)'
    if booking_history.cancelled(root,row):return 'Annulée'
    if state in ('sending','unknown'):return 'Check-out à vérifier'
    return 'Confirmée' if row['state']=='confirmed' else 'Incertaine'

def checkout_form(ident,csrf,root,row,now,busy,cfg):
    if busy or not cfg or not cfg['consent'] or not checkout.eligible(root,row,now):return ''
    return ('<details><summary>Libérer cette place (check-out)</summary>'+form(csrf,'checkout_booking',ident)+hidden('date',row['date'])+hidden('booking_id',booking_history.key(row))+
            '<p class="muted">Place '+e(seat_label(row))+' · '+e(row['start']+' – '+row['end'])+' · Code '+e(row['checkin_code'])+'</p>'+
            switch('confirm_checkout','Je quitte cette place et je confirme le check-out réel.')+'<button class="secondary">Confirmer le check-out</button></form></details>')

def short_day(s):
    try:return date.fromisoformat(s).strftime('%d/%m/%Y')
    except (ValueError,TypeError):return s
def field(name,label,value='',kind='text',extra=''):
    return f'<label>{e(label)}<input name="{name}" type="{kind}" value="{e(value)}" {extra}></label>'
def seat_field(name,label,value=''):
    return '<label>'+e(label)+'<textarea name="'+e(name)+'" rows="3" maxlength="16000">'+e(value)+'</textarea><small class="muted">IDs ou liens séparés par des espaces, virgules ou retours à la ligne · jusqu’à 100 places.</small></label>'
def switch(name,label,checked=False):return f'<label class="check"><input type="checkbox" name="{name}" value="1" {"checked" if checked else ""}>{e(label)}</label>'
def hidden(name,value):return f'<input type="hidden" name="{name}" value="{e(value)}">'
def header(title,desc=''):return f'<header><p class="eyebrow">BOOKIT AUTO / ULIÈGE</p><h1>{e(title)}</h1><p class="muted">{e(desc)}</p></header>'
def url(account,tab='home',**extra):return './?'+urlencode({'account':account,'tab':tab,**extra})
def form(csrf,action,ident):return '<form method="post" action="./">'+hidden('csrf',csrf)+hidden('action',action)+hidden('account',ident)

def sync_button(ident,csrf):
    return form(csrf,'mail_sync_now',ident)+'<button class="secondary">Synchroniser les mails</button></form>'

def imap_panel(store,coord,ident,csrf):
    sync=store.mail_sync_config()
    service=getattr(coord,'mail_sync',None)
    phase=getattr(service,'phase','waiting') if sync.get('enabled') else 'disabled'
    label={'ready':'Lecture IMAP opérationnelle','checking':'Lecture en cours','error':'Erreur — nouvelle tentative prévue','paused':'En pause pendant la réservation','disabled':'Non configuré ou désactivé','waiting':'En attente de la première lecture'}.get(phase,'En attente')
    counts=store.counts(ident);common=store.unassigned_counts()
    error=store.setting('mail_sync_last_error')
    return ('<article><h2>Import automatique IMAP</h2><p><strong>'+e(label)+'</strong> · client direct Bookit Auto</p>'
            '<p>Dernière lecture réussie : '+e(store.setting('mail_sync_last_success','—'))+'</p>'
            +('<p class="notice">Dernière erreur : '+e(error)+'</p>' if error and sync.get('enabled') else '')
            +'<div class="fields"><p>Messages traités (compte) : '+e(counts.get('applied',0))+'</p><p>En attente : '+e(counts.get('pending',0))+'</p><p>À vérifier : '+e(counts.get('review',0))+'</p><p>Non attribués (tous comptes) : '+e(common.get('pending',0))+'</p><p>Ambigus / à vérifier (tous comptes) : '+e(common.get('review',0))+'</p></div>'
            + (sync_button(ident,csrf) if sync.get('enabled') and service else '<a href="'+e(url(ident,'settings'))+'">Configurer l’IMAP direct</a>' if not sync.get('enabled') else '')
            +'<p class="muted">Lecture seule du dossier Gmail, reprise par UID, une boîte pour tous les comptes.</p></article>')

def mail_audit_panel(store,items):
    config=store.mail_sync_config()
    rows=store.mail_audit_rows(50)
    names={a['id']:a['label'] for a in items}
    stages={'queued':'Ajouté à la file','duplicate':'Doublon reconnu','reference_enriched':'Référence officielle complétée','reference_conflict':'Références incompatibles — à vérifier','assigned':'Compte identifié','applied':'Appliqué','review':'À vérifier','ignored':'Ignoré','scan_complete':'Lecture terminée','connection':'État de la connexion','pending':'Rapprochement en attente','error':'Erreur de lecture','recovered':'Connexion rétablie'}
    sources={'ha_event':'Ancien import HA (historique)','gmail_sync':'IMAP Bookit Auto','router':'Attribution','reconcile':'Traitement'}
    parts=['<article><h2>Historique IMAP · tous les comptes</h2><p>IMAP direct : <strong>'+('Actif' if config.get('enabled') else 'Désactivé')+'</strong> · dernière lecture réussie : '+e(store.setting('mail_sync_last_success','—'))+'</p><details><summary>Dernières étapes ('+e(len(rows))+')</summary>']
    for row in rows:
        d=row['detail'];description=' · '.join(str(d[k]) for k in ('kind','day','start','end','label','reason','exception_type','messages','uid','state') if k in d)
        parts.append('<div class="line"><div><strong>'+e(stages.get(row['stage'],row['stage']))+' · '+e(sources.get(row['source'],row['source']))+'</strong><p>'+e(row['at'])+' · '+e(names.get(row['account'],'—'))+'</p><small>'+e(description)+('</small><small>Réf. '+e(row['ref'][:12]) if row['ref'] else '')+'</small></div></div>')
    if not rows:parts.append('<p>Aucun événement enregistré depuis cette mise à jour.</p>')
    parts.append('</details><p class="muted">Les 3 000 dernières étapes sont conservées et exportées dans le ZIP, sans corps de mail ni code.</p></article>')
    return ''.join(parts)

def incidents_panel(store,items,ident,now,compact=False,csrf=None):
    rows=[]
    cutoff=(now.date()-timedelta(days=7)).strftime('%Y%m%d')
    for account in items:
        root=store.root_for(account['id'])
        for name,summary in report_web.read_incidents(root,cutoff):rows.append((name,account,summary))
    if not rows:return ''
    rows.sort(key=lambda r:r[0],reverse=True)
    tab='home' if compact else 'diagnostics'
    bulk=form(csrf,'incidents_dismiss_all',ident)+hidden('return_tab',tab)+'<button class="secondary">Effacer toutes les alertes</button></form>' if csrf else ''
    def details(s):
        return '; '.join(x for x in dict.fromkeys(s['incidents']) if x!=s['label'])
    if compact:
        name,account,s=rows[0]
        return '<article class="incident-card" role="alert"><div class="line"><div><strong>'+e(len(rows))+' incident(s) récent(s) · '+e(account['label'])+' · '+e(s['label'])+'</strong>'+('<p>'+e(details(s))+'</p>' if details(s) else '')+'</div><a href="'+e(url(ident,'diagnostics'))+'">Diagnostics</a></div>'+bulk+'<small>Les rapports JSON sont conservés.</small></article>'
    parts=['<article class="incident-card" role="alert"><div class="line"><h2>Incidents récents · tous les comptes ('+e(len(rows))+')</h2>'+bulk+'</div>']
    for name,account,s in rows:
        dismiss=form(csrf,'incident_dismiss',ident)+hidden('return_tab',tab)+hidden('incident_account',account['id'])+hidden('report',name)+'<button class="secondary">Effacer</button></form>' if csrf else ''
        parts.append('<div class="line"><div><strong>'+e(account['label'])+' · '+e(s['label'])+'</strong><p>'+e(short_day(s['target']))+(' — '+e(details(s)) if details(s) else '')+'</p><small>'+e(report_web.date_label(s['time']))+(' · '+e(s['retries'])+' reprise(s)' if s['retries'] else '')+'</small></div><div class="watch-actions"><a href="./?'+e(urlencode({'account':account['id'],'report':name}))+'">JSON</a>'+dismiss+'</div></div>')
    return ''.join(parts)+'<p class="muted"><small>Effacer une alerte ne supprime ni son rapport JSON, ni une réservation.</small></p></article>'

def recovery_label(row):
    return {'queued':'En attente de lancement','running':'En cours','waiting':'Nouvelle tentative prévue','finished':report_web.CYCLE_LABELS.get(row.get('reason'),'Terminée')}[row['state']]

def recovery_panel(root,now,compact=False):
    rows=[row for row in recovery.recent(root,now,limit=30) if row["state"]!="finished"][:1 if compact else 8]
    if not rows:return ''
    parts=['<article><h2>'+('Tentative en cours' if compact else 'Tentatives en cours')+'</h2>']
    for row in rows:
        wanted=row['intent'];status=row['state'];reason=row.get('reason') or row.get('previous_reason')
        label=recovery_label(row)
        details=report_web.CYCLE_LABELS.get(reason,'')
        if row.get('last_reason'):details=report_web.CYCLE_LABELS.get(row['last_reason'],details)
        style='incident-card' if status=='waiting' else ''
        parts.append('<div class="line '+style+'"><div><strong>'+e(short_day(wanted['date']))+' · '+e(label)+'</strong><p>'+e(wanted['start']+' – '+wanted['end'])+(' · Reprise n°'+e(row['cycle']-1) if row['cycle']>1 else '')+'</p>')
        if details and details!=label:parts.append('<small>'+e(details)+'</small>')
        if status=='waiting':parts.append('<p><strong>Reprise à '+e(report_web.date_label(row['due_at']))+'</strong></p>')
        parts.append('</div></div>')
    return ''.join(parts)+'</article>'

MONTHS=('janvier','février','mars','avril','mai','juin','juillet','août','septembre','octobre','novembre','décembre')

def watch_label(row):
    return watch_v1.LABELS.get(row.get('reason'),report_web.CYCLE_LABELS.get(row.get('reason'),'Surveillance terminée'))

def watch_details(row,now,show_date=True):
    state=watch_v1.state_label(row,now)
    reason=watch_label(row)
    parts=['<p><strong>'+e(state)+'</strong>'+(' · '+e(short_day(row['date'])) if show_date else '')+'</p>',
           '<p>Début entre '+e(row['earliest'])+' et '+e(row['latest'])+' · Fin à '+e(row['end'])+' · '+e(len(row['seats']))+' place(s)</p>']
    if row['state']=='waiting':
        next_at=max(watch_v1.first_scan(row),watch_v1.aware(row['next_at']))
        cutoff=recovery.instant_cutoff(*watch_v1.times(row)[1:])
        if next_at<cutoff:parts.append('<p><strong>Prochaine vérification : '+e(report_web.date_label(next_at.isoformat()))+'</strong></p>')
        else:parts.append('<p>Dernière série programmée ; échéance '+e(report_web.date_label(cutoff.isoformat()))+'</p>')
    if reason!=state and row.get('reason')!='scheduled':parts.append('<p class="muted">'+e(reason)+'</p>')
    if 'opening' in row:parts.append('<p class="muted">Ouverture de la bibliothèque : '+e(row['opening'])+'</p>')
    elif row['state']!='finished':parts.append('<p class="muted">Heure d’ouverture à confirmer (08:00 par défaut).</p>')
    if row.get('last_at'):
        old_check=watch_v1.aware(row['last_at']).date().isoformat()!=row['date']
        parts.append('<p><small>'+('Ancien contrôle avant le jour demandé : ' if old_check else 'Dernière vérification : ')+e(report_web.date_label(row['last_at']))+' · '+e(row['scans'])+' série(s)</small></p>')
    else:parts.append('<p><small>Aucune vérification effectuée.</small></p>')
    if show_date:parts.append('<p><small>Enregistrée le '+e(report_web.date_label(row['created_at']))+'</small></p>')
    return ''.join(parts)

def watch_form(ident,csrf,ds,row,action):
    labels={'watch_update':'Enregistrer les modifications','watch_restart':'Réactiver avec ces réglages','watch_start':'Surveiller et réserver'}
    return form(csrf,action,ident)+hidden('date',ds)+(hidden('watch_id',row['id']) if 'id' in row else '')+'<div class="watch-fields">'+field('opening','Ouverture de la bibliothèque',row['opening'],'time','required')+field('earliest','Début au plus tôt',row['earliest'],'time','required')+field('latest','Début au plus tard',row['latest'],'time','required')+field('end','Fin souhaitée',row['end'],'time','required')+'</div>'+seat_field('seats','Places (ordre de préférence)',', '.join(map(str,row['seats'])))+'<button>'+labels[action]+'</button></form>'

def watch_diagnostics(ident,root,now):
    row=watch_v1.read(root)
    if row:
        return '<article><h2>Surveillance des disponibilités</h2>'+watch_details(row,now)+'<details><summary>Places enregistrées</summary><p class="seat-list">'+e(', '.join(map(str,row['seats'])))+'</p></details><a href="'+e(url(ident,'planning',day=row['date']))+'#calendar">Voir dans le calendrier</a></article>'
    return '<article><h2>Surveillance des disponibilités</h2><p>'+('Fichier de surveillance illisible — vérifier le stockage.' if exists(watch_v1.path(root)) else 'Aucune surveillance enregistrée pour ce compte.')+'</p></article>'

def watch_panel(ident,csrf,root,cfg,now,selected,pair,busy,protected):
    row=watch_v1.read(root);ds=selected.isoformat();parts=[]
    if not row and exists(watch_v1.path(root)):
        return '<p class="notice">Fichier de surveillance illisible — vérifier les diagnostics.</p>'
    if row and row['date']==ds:
        finished=row['state']=='finished'
        parts.append('<section class="day-action watch-box'+(' watch-ended' if finished else '')+'"><div class="line"><strong>Surveillance</strong><a href="'+e(url(ident,'planning',day=ds))+'#calendar">Actualiser</a></div>'+watch_details(row,now,show_date=False))
        parts.append('<details><summary>Places enregistrées ('+e(len(row['seats']))+')</summary><p class="seat-list">'+e(', '.join(map(str,row['seats'])))+'</p></details>')
        can_edit=not busy and not protected and cfg is not None and cfg['consent'] and cfg['username'] and cfg['password'] and recovery.instant_open(selected,now)
        if can_edit and row['state'] in ('waiting','finished'):
            params={**row,'opening':row.get('opening',watch_v1.DEFAULT_OPENING)}
            action='watch_restart' if finished else 'watch_update'
            label='Modifier et réactiver' if finished else 'Modifier la surveillance'
            parts.append('<details class="watch-edit"><summary class="button secondary">'+label+'</summary>'+watch_form(ident,csrf,ds,params,action)+'</details>')
        elif finished and protected:
            parts.append('<p class="muted">Une autre demande est en cours : attendez sa fin.</p>')
        elif busy:
            parts.append('<p class="muted">Opération en cours. Les modifications et la suppression seront disponibles à sa fin.</p>')
        elif finished and not recovery.instant_open(selected,now):
            parts.append('<p class="muted">Cette journée n’est plus réservable.</p>')
        actions=[]
        if not finished:
            actions.append(form(csrf,'watch_stop',ident)+hidden('date',ds)+hidden('watch_id',row['id'])+'<button class="secondary">Arrêter la surveillance</button></form>')
        if not busy:
            actions.append(form(csrf,'watch_delete',ident)+hidden('date',ds)+hidden('watch_id',row['id'])+'<button class="secondary watch-delete">Supprimer la surveillance</button></form>')
        if actions:parts.append('<div class="watch-actions">'+''.join(actions)+'</div>')
        if not busy:parts.append('<p class="muted"><small>La suppression ne touche ni aux réservations, ni aux codes, ni aux journaux conservés.</small></p>')
        return ''.join(parts)+'</section>'
    if protected or busy or cfg is None or not cfg['consent'] or not cfg['username'] or not cfg['password'] or not recovery.instant_open(selected,now):return ''.join(parts)
    if row and row['state']!='finished':
        return ''.join(parts)+'<p class="muted">Surveillance déjà enregistrée le <a href="'+e(url(ident,'planning',day=row['date']))+'#calendar">'+e(short_day(row['date']))+'</a>.</p>'
    start,end=pair or configuration.interval_for(selected,cfg)
    if not start or not end:return ''.join(parts)
    earliest=datetime.combine(selected,start,configuration.TZ)
    stop=datetime.combine(selected,end,configuration.TZ)
    if selected==now.date() and now>=recovery.instant_cutoff(earliest,stop):
        earliest=now.replace(second=0,microsecond=0,minute=30 if now.minute>=30 else 0)
    latest=min(earliest+timedelta(hours=2),stop-watch_v1.MIN_DURATION)
    if earliest>latest or now>=recovery.instant_cutoff(latest,stop):return ''.join(parts)
    params={'opening':row.get('opening',watch_v1.DEFAULT_OPENING) if row else watch_v1.DEFAULT_OPENING,'earliest':earliest.strftime('%H:%M'),'latest':latest.strftime('%H:%M'),'end':stop.strftime('%H:%M'),'seats':configuration.seats_for(selected,cfg)}
    parts.append('<section class="day-action"><details><summary><strong>Surveiller une place libre</strong></summary><p class="muted">Vérifiez l’heure réelle d’ouverture. Le jour choisi, première série à l’ouverture + 30 min, puis toutes les 30 min : jusqu’à 5 passages espacés de 5 s. Arrêt dès qu’un créneau complet est trouvé, en cas de refus ou d’échéance. Le début peut être décalé dans la plage choisie ; la fin reste fixe.</p>'+watch_form(ident,csrf,ds,params,'watch_start')+'</details></section>')
    return ''.join(parts)

def calendar_panel(ident,csrf,root,raw,cfg,history,now,selected_day,busy):
    selected=calendar_v1.selected_date(selected_day,now.date());first=selected.replace(day=1)
    prev=first-timedelta(days=1);next_month=(first+timedelta(days=32)).replace(day=1)
    jobs=cfg.get('jobs',[]) if cfg else [];bookings=booking_history.by_day(root,history);watch=watch_v1.read(root)
    attempts={}
    for attempt in recovery.recent(root,now,limit=30):attempts.setdefault(attempt['intent']['date'],attempt)
    def tm(t):return t.strftime('%H:%M') if t else ''
    def interval_label(pair):return ' – '.join(tm(t) for t in pair) if pair and all(pair) else ''
    parts=['<article id="calendar"><div class="calendar-header"><h2>'+e(MONTHS[first.month-1].capitalize()+' '+str(first.year))+'</h2><div class="calendar-nav"><a class="button secondary" href="'+e(url(ident,'planning',day=prev.isoformat()))+'#calendar" aria-label="Mois précédent">‹</a><a class="button secondary" href="'+e(url(ident,'planning',day=now.date().isoformat()))+'#calendar">Aujourd’hui</a><a class="button secondary" href="'+e(url(ident,'planning',day=next_month.isoformat()))+'#calendar" aria-label="Mois suivant">›</a></div></div><p class="muted">Choisissez un jour pour réserver, ajuster ses horaires et places ou retrouver son code.</p><div class="month-grid">']
    for label in DAYS:parts.append('<div class="weekday">'+e(label[:3])+'</div>')
    for week in calendar_v1.month_cells(selected):
        for day in week:
            ds=day.isoformat();row=bookings.get(ds);js=[j for j in jobs if j['day']==day];pair=calendar_v1.interval(day,cfg);skip=ds in raw.get('skip_dates',[])
            styles=['calendar-day']
            if day.month!=first.month:styles.append('other-month')
            if day==selected:styles.append('chosen-day')
            if day==now.date():styles.append('today')
            if row:
                label=booking_label(root,row)
                time_label=row['start']+' – '+row['end'];styles.append('booked' if label=='Confirmée' else 'skipped' if booking_history.released(root,row) else 'attention')
            elif watch and watch['date']==ds:
                label=watch_v1.state_label(watch,now);time_label=watch['earliest']+' – '+watch['end'];styles.append('skipped' if watch['state']=='finished' else 'custom-day')
            elif ds in attempts:
                attempt=attempts[ds];label=recovery_label(attempt);time_label=attempt['intent']['start']+' – '+attempt['intent']['end'];styles.append('custom-day' if attempt['state'] in ('queued','running') else 'attention' if attempt['state']=='waiting' or attempt.get('reason')=='submission_unknown' else 'skipped')
            elif skip:label='Ignoré';time_label='';styles.append('skipped')
            elif js:
                label='Ponctuel'+(' + habituel' if pair else '');time_label=interval_label((js[0]['start'],js[0]['end']));styles.append('custom-day')
            elif pair:
                label='Ajusté' if ds in raw.get('date_overrides',{}) or ds in raw.get('date_seats',{}) else 'Habituel'
                time_label=interval_label(pair);styles.append('custom-day' if label=='Ajusté' else 'habitual')
                if cfg['mode']!='schedule':label+=' · pause'
                elif not calendar_v1.editable(day,cfg,root,now):label+=' · passé'
            else:label='';time_label=''
            parts.append('<a class="'+e(' '.join(styles))+'" href="'+e(url(ident,'planning',day=ds))+'#calendar"><strong>'+e(day.day)+'</strong><span class="cal-time">'+e(time_label)+'</span><small>'+e(label)+'</small>'+('<small>Code : '+e(row['checkin_code'] or 'En attente')+'</small>' if row else '')+'</a>')
    parts.append('</div><div class="calendar-edit"><h3>'+e(DAYS[selected.weekday()]+' '+selected.strftime('%d/%m/%Y'))+'</h3>')
    ds=selected.isoformat();row=bookings.get(ds);pair=calendar_v1.interval(selected,cfg)
    selected_jobs=[(i,j) for i,j in enumerate(raw.get('scheduled_jobs',[])) if j['date']==ds]
    attempt=attempts.get(ds)
    active_attempt=attempt if attempt and attempt['state']!='finished' else None
    watch_content=watch_panel(ident,csrf,root,cfg,now,selected,pair,busy,bool(active_attempt and not active_attempt.get('watch_id')))
    watch_first=bool(watch and watch['date']==ds and not row)
    if watch_first:parts.append(watch_content)
    for row in [r for r in history if r['date']==ds]:
        cancelled=booking_history.released(root,row)
        checkout_state=booking_history.checkout_state(root,row)
        parts.append('<p><strong>'+e(booking_label(root,row))+'</strong> · '+e(row['start']+' – '+row['end'])+' · Place '+e(seat_label(row))+'</p><p class="booking-code">Code : '+e(row['checkin_code'] or 'En attente')+'</p>')
        if not booking_history.checkin_blocked(root,row) and selected==now.date() and row['state']=='confirmed' and checkin.eligibility(row,now) in ('missing_code','awaiting_presence') and checkin.stored_state(root,row) is None:
            parts.append('<p class="notice">Check-in à effectuer maintenant'+(' — code en attente' if not row['checkin_code'] else '')+'. <a href="https://bookit.lib.uliege.be/r/checkin" target="_blank" rel="noopener noreferrer">Ouvrir le check-in officiel</a></p>')
        if not busy and not cancelled and row['state']=='confirmed' and selected>=now.date():
            parts.append(form(csrf,'code',ident)+hidden('date',ds)+hidden('booking_id',booking_history.key(row))+hidden('calendar','1')+field('code','Code reçu',row['checkin_code'],extra='required maxlength="32" autocomplete="off"')+'<button class="secondary">Enregistrer le code</button></form>')
            if row['checkin_code']:parts.append(form(csrf,'delete_code',ident)+hidden('date',ds)+hidden('booking_id',booking_history.key(row))+hidden('calendar','1')+switch('confirm_delete','Confirmer la suppression du code')+'<button class="secondary">Supprimer le code</button></form>')
        if checkout_state:parts.append('<p class="muted">'+e(checkout.OUTCOMES[checkout_state])+'</p>')
        parts.append(checkout_form(ident,csrf,root,row,now,busy,cfg))
        cancellation_state=reservation_actions.read_state(root,row)
        if cancellation_state:parts.append('<p class="muted">'+e(reservation_actions.OUTCOMES[cancellation_state])+'</p>')
        if not busy and not cancelled and cfg and cfg['consent'] and reservation_actions.eligible(root,row,now):
            parts.append('<details><summary>Annuler cette réservation</summary>'+form(csrf,'cancel_booking',ident)+hidden('date',ds)+hidden('booking_id',booking_history.key(row))+switch('confirm_cancel','Je confirme l’annulation de cette place et de ce créneau.')+'<button class="secondary">Annuler sur Bookit</button></form></details>')
        elif not cancelled and selected>=now.date() and row['state']=='confirmed' and reservation_actions.read_reference(root,row) is None and (selected>now.date() or row.get('start','')>now.strftime('%H:%M')):
            parts.append('<p class="muted">Lien d’annulation non importé : utilisez le mail de confirmation ou activez le rattrapage Gmail.</p>')
        parts.append('<p><a href="https://bookit.lib.uliege.be/" target="_blank" rel="noopener noreferrer">Ouvrir Bookit</a>'+(' · <a href="https://bookit.lib.uliege.be/r/checkout" target="_blank" rel="noopener noreferrer">Check-out officiel</a>' if selected==now.date() and not cancelled else '')+'</p>')
    if active_attempt:
        parts.append('<p><strong>'+e(recovery_label(attempt))+'</strong> · '+e(attempt['intent']['start']+' – '+attempt['intent']['end'])+' · <a href="'+e(url(ident,'planning',day=ds))+'#calendar">Actualiser</a></p>')
        if attempt['state']=='waiting':parts.append('<p>Reprise à '+e(report_web.date_label(attempt['due_at']))+'</p>')
        if not busy and attempt.get('instant') and not attempt.get('watch_id') and attempt['state'] in ('queued','waiting'):
            parts.append(form(csrf,'cancel_now',ident)+hidden('date',ds)+'<button class="secondary">Arrêter cette demande</button></form>')
    elif busy:parts.append('<p class="muted">Compte occupé : attendez la fin de l’opération.</p>')
    elif cfg:
        if attempt:parts.append('<p class="muted">Dernier résultat : '+e(recovery_label(attempt))+(' · '+e(report_web.CYCLE_LABELS.get(attempt['last_reason'],'')) if attempt.get('last_reason') else '')+'</p>')
        for i,j in selected_jobs:
            parsed=job_plan.parse([j],configuration.TZ)[0]
            parts.append('<p>Ancienne demande programmée · '+e(j['at'].replace('T',' '))+'</p>')
            if calendar_v1.editable_job(parsed,root,now):
                parts.append(form(csrf,'edit_job_hours',ident)+hidden('index',i)+hidden('date',ds)+'<div class="fields">'+field('start','Début',j['start'],'time','required')+field('end','Fin',j['end'],'time','required')+'</div><button>Ajuster ce créneau ponctuel</button></form>')
                parts.append(form(csrf,'remove_job',ident)+hidden('index',i)+hidden('date',ds)+hidden('calendar','1')+'<button class="secondary">Retirer la demande programmée</button></form>')
            else:parts.append('<p class="muted">Déjà exécutée ou trop tard pour la modifier.</p>')
        default_pair=pair or configuration.interval_for(selected,cfg)
        day_seats=configuration.seats_for(selected,cfg)
        if calendar_v1.seats_editable(selected,cfg,now):
            summary='Places pour ce jour · '+str(day_seats[0])+(' · personnalisées' if ds in cfg.get('date_seats',{}) else ' · habituelles')
            parts.append('<details class="day-action"><summary>'+e(summary)+'</summary><p class="muted">Préférences de ce jour uniquement, pour le planning et les nouvelles demandes. Ne modifie pas une réservation ou une surveillance déjà enregistrée.</p>'+form(csrf,'calendar_seats_save',ident)+hidden('date',ds)+seat_field('seats','Places souhaitées, par ordre',', '.join(map(str,day_seats)))+'<button>Enregistrer les places du jour</button></form>')
            if ds in cfg.get('date_seats',{}):
                parts.append(form(csrf,'calendar_seats_reset',ident)+hidden('date',ds)+'<button class="secondary">Rétablir les places habituelles</button></form>')
            parts.append('</details>')
        if calendar_v1.editable(selected,cfg,root,now) and not selected_jobs:
            parts.append('<section class="day-action"><h4>Prévoir ce jour</h4><p class="muted">Lancement '+e(calendar_v1.opening_for(selected,cfg).strftime('%d/%m à %H:%M:%S'))+' · place '+e(day_seats[0])+(' · planning en pause' if cfg['mode']!='schedule' else '')+'</p>')
            parts.append(form(csrf,'calendar_save',ident)+hidden('date',ds)+'<div class="fields">'+field('start','Début',tm(default_pair[0]),'time','required')+field('end','Fin',tm(default_pair[1]),'time','required')+'</div><button>Enregistrer pour ce jour</button></form>')
            if ds in raw.get('date_overrides',{}) or ds in raw.get('skip_dates',[]):
                parts.append(form(csrf,'calendar_reset',ident)+hidden('date',ds)+'<button class="secondary">Revenir au planning habituel</button></form>')
            parts.append('</section>')
        if recovery.instant_open(selected,now) and not (watch and watch['date']==ds and watch['state']!='finished'):
            if cfg['consent'] and cfg['username'] and cfg['password']:
                parts.append('<section class="day-action"><h4>Réserver maintenant</h4><p class="muted">Nouvelle demande réelle, sans annuler de réservation existante ni changer le planning. Le créneau peut commencer dans la demi-heure en cours si Bookit le propose encore.</p>')
                instant_start,instant_end=default_pair
                if selected==now.date() and instant_start and instant_end and now>=recovery.instant_cutoff(datetime.combine(selected,instant_start,configuration.TZ),datetime.combine(selected,instant_end,configuration.TZ)):
                    instant_start=now.replace(second=0,microsecond=0,minute=30 if now.minute>=30 else 0).time()
                    if instant_start>=instant_end:instant_end=None
                parts.append(form(csrf,'book_now',ident)+hidden('date',ds)+'<div class="fields">'+field('start','Début',tm(instant_start),'time','required')+field('end','Fin',tm(instant_end),'time','required')+'</div>'+seat_field('seats','Places souhaitées, par ordre (IDs ou liens)',', '.join(map(str,day_seats)))+'<button>Réserver maintenant</button></form></section>')
            else:parts.append('<p class="muted">Complétez le compte et son consentement pour réserver.</p>')
        elif not recovery.instant_open(selected,now) and selected>=now.date() and not calendar_v1.editable(selected,cfg,root,now):parts.append('<p class="muted">La journée n’est pas encore ouverte à la réservation immédiate.</p>')
        if selected>=now.date():
            action='unskip' if ds in raw.get('skip_dates',[]) else 'skip'
            parts.append(form(csrf,action,ident)+hidden('date',ds)+hidden('calendar','1')+'<button class="secondary">'+('Rétablir le planning de ce jour' if action=='unskip' else 'Ignorer ce jour dans le planning')+'</button></form>')
    if not watch_first:parts.append(watch_content)
    return ''.join(parts)+'</div></article>'

def next_days_panel(ident,root,history,status,now):
    bookings=booking_history.by_day(root,history);plans={};watch=watch_v1.read(root)
    for plan in status['plans']:plans.setdefault(plan['target'],plan)
    attempts={}
    for attempt in recovery.recent(root,now,limit=30):attempts.setdefault(attempt['intent']['date'],attempt)
    parts=['<article><div class="calendar-header"><h2>Les 7 prochains jours</h2><a href="'+e(url(ident,'planning'))+'">Voir le calendrier</a></div><div class="week-cards">']
    for i in range(7):
        day=now.date()+timedelta(days=i);ds=day.isoformat();row=bookings.get(ds);plan=plans.get(ds)
        style='';label='Aucune réservation';hours='';code=''
        if row:
            cancelled=booking_history.released(root,row)
            label=booking_label(root,row)
            confirmed=label=='Confirmée'
            style='booked' if confirmed else 'skipped' if cancelled else 'attention'
            hours=row['start']+' – '+row['end']
            code=row['checkin_code'] or 'Code en attente' if confirmed else ''
            place='Place '+seat_label(row)
        elif watch and watch['date']==ds:
            label=watch_v1.state_label(watch,now);hours=watch['earliest']+' – '+watch['end'];style='skipped' if watch['state']=='finished' else 'custom-day';place=watch_label(watch)
        elif ds in attempts:
            attempt=attempts[ds];label=recovery_label(attempt);hours=attempt['intent']['start']+' – '+attempt['intent']['end'];style='custom-day' if attempt['state'] in ('queued','running') else 'attention' if attempt['state']=='waiting' or attempt.get('reason')=='submission_unknown' else 'skipped';place='Reprise prévue' if attempt['state']=='waiting' else ''
        elif plan:
            label='À réserver';hours=plan['start']+' – '+plan['end'];style='habitual'
            place='Lancement '+short_day(plan['opening'][:10])+' · '+plan['opening'][11:19]
        else:place=''
        parts.append('<a class="calendar-day '+style+(' today' if i==0 else '')+'" href="'+e(url(ident,'planning',day=ds))+'#calendar"><small>'+('Aujourd’hui' if i==0 else DAYS[day.weekday()][:3])+'</small><strong>'+e(day.strftime('%d/%m'))+'</strong><span class="cal-time">'+e(hours)+'</span><small>'+e(label)+'</small><small>'+e(place)+'</small>'+('<span class="booking-code">'+e(code)+'</span>' if code else '')+'</a>')
    return ''.join(parts)+'</div></article>'

def render(store,coord,ident,tab,csrf,notice='',selected_day=None):
    items=store.list();a=next((x for x in items if x['id']==ident),items[0]);ident=a['id'];root=store.root_for(ident);raw=a['raw'];now=datetime.now(configuration.TZ)
    try:cfg=accounts.validate(raw);status=haos.public_status(cfg,root)
    except ValueError:cfg=None;status={'plans':[],'mode':'invalid'}
    with coord.lock:busy=ident in coord.active;result=coord.results.get(ident,'')
    history=booking_history.read(root);today=now.date().isoformat();current=booking_history.by_day(root,history).get(today)
    nav=[('home','Accueil'),('planning','Calendrier'),('places','Places'),('accounts','Comptes'),('settings','Réglages'),('diagnostics','Diagnostics')]
    parts=['<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Bookit Auto</title><style>'+CSS+'</style></head><body><aside><div class="brand">B<span>Bookit Auto</span></div><p class="muted">ULiège · 1.0 bêta</p><nav>']
    for key,label in nav:parts.append(f'<a class="{"selected" if tab==key else ""}" href="{e(url(ident,key))}">{label}</a>')
    parts.append('</nav><div class="accounts"><p class="eyebrow">COMPTES</p>')
    for item in items:parts.append(f'<a class="{"selected" if item["id"]==ident else ""}" href="{e(url(item["id"],tab))}">{e(item["label"])}{" · principal" if item["owner"] else ""}</a>')
    parts.append('</div></aside><main>')
    if notice:parts.append(f'<p class="notice" role="status">{e(notice)}</p>')
    for seat,group in accounts.primary_conflicts(items).items():
        parts.append('<article class="incident-card" role="alert"><strong>Place principale en double : '+e(seat)+'</strong><p>'+e(', '.join(item['label'] for item in group))+' · Planning automatique bloqué pour : '+e(', '.join(item['label'] for item in group[1:]))+'.</p><a href="'+e(url(ident,'places'))+'">Modifier les places principales</a></article>')
    if raw.get('migration_notice') in ('fixed_disabled','fixed_review'):parts.append('<p class="notice">Migration : le mode fixe est de nouveau disponible dans Réglages. Vérifiez la source et réactivez explicitement le check-in.</p>')
    elif raw.get('migration_notice')=='review_required':parts.append('<p class="notice">Planning importé en pause. Vérifiez les réglages, puis activez le mode Automatique.</p>')
    if busy:parts.append('<p class="notice">Opération en cours — configuration verrouillée pour ce compte.</p>')
    if tab=='home':
        parts.append(header('Bonjour, '+a['label'],'État local des réservations et prochaines actions.'))
        parts.append(incidents_panel(store,items,ident,now,compact=True,csrf=csrf))
        parts.append(next_days_panel(ident,root,history,status,now))
        parts.append('<div class="summary"><article><h2>Présence aujourd’hui</h2>')
        if current:
            cancelled=booking_history.released(root,current);state=booking_label(root,current)
            parts.append(f'<p>{e(state)} · Check-in : {e({"confirmed":"confirmé","unknown":"incertain","not_confirmed":"non confirmé"}.get(checkin.stored_state(root,current),"non confirmé"))}</p>')
            if not cancelled and current['state']=='confirmed':
                if not booking_history.checkin_blocked(root,current):parts.append('<a class="button secondary" href="https://bookit.lib.uliege.be/r/checkin" target="_blank" rel="noopener noreferrer">Check-in officiel</a> ')
                parts.append('<a class="button secondary" href="https://bookit.lib.uliege.be/r/checkout" target="_blank" rel="noopener noreferrer">Check-out officiel</a>')
                parts.append(checkout_form(ident,csrf,root,current,now,busy,cfg))
                state=booking_history.checkout_state(root,current)
                if state:parts.append('<p class="muted">'+e(checkout.OUTCOMES[state])+'</p>')
        else:parts.append('<p>Aucune réservation connue aujourd’hui.</p>')
        parts.append('</article><article><span class="eyebrow">AUTOMATISATION</span><h2>'+e({'idle':'En pause','schedule':'Active','diagnostic':'Diagnostic'}.get(status['mode'],'À vérifier'))+'</h2><p>'+e({'booking:retry_waiting':'Reprise prévue','booking:confirmed':'Dernière réservation confirmée','booking:submission_unknown':'Vérification requise','waiting_internal_conflict':'Conflit de places entre comptes','duplicate_primary':'Place principale en double — corriger dans Places','invalid_configuration':'Configuration à vérifier'}.get(result,'Consultez les diagnostics si nécessaire' if result else 'En attente'))+'</p><a class="button secondary" href="'+e(url(ident,'planning'))+'">Modifier le planning</a></article></div>')
        parts.append(recovery_panel(root,now,compact=True))
        parts.append('<article><details><summary><strong>Historique et gestion des codes</strong></summary>')
        for r in history[:60]:
            state=booking_label(root,r);parts.append(f'<div class="line"><strong>{e(short_day(r["date"]))}</strong><span>{e(r["start"])} – {e(r["end"])} · {e(seat_label(r))}</span><small>{e(state)}</small></div>')
            parts.append('<p><strong>Code : '+e(r['checkin_code'] or 'Non enregistré')+'</strong></p>')
            if r['state']=='confirmed' and not booking_history.released(root,r) and r['date']>=today:
                parts.append(form(csrf,'code',ident)+hidden('date',r['date'])+hidden('booking_id',booking_history.key(r))+field('code','Code reçu',r['checkin_code'],extra='required maxlength="32" autocomplete="off"')+'<button class="secondary">Enregistrer le code</button></form>')
                if r['checkin_code']:parts.append(form(csrf,'delete_code',ident)+hidden('date',r['date'])+hidden('booking_id',booking_history.key(r))+switch('confirm_delete','Confirmer la suppression du code')+'<button class="secondary">Supprimer le code</button></form>')
        for day in booking_history.invalid_guards(root,history):parts.append(f'<p class="notice">Historique illisible : {e(day)} — vérifier les anciens résultats.</p>')
        parts.append('</details></article>')
    elif tab=='planning':
        parts.append(header('Calendrier','Réservations et horaires par jour.'))
        parts.append(calendar_panel(ident,csrf,root,raw,cfg,history,now,selected_day,busy))
        parts.append('<article><details><summary><strong>Préremplir le calendrier · semaine habituelle</strong></summary>'+form(csrf,'plan',ident)+'<label>Mode<select name="mode">'+''.join(f'<option value="{m}" {"selected" if raw.get("mode")==m else ""}>{n}</option>' for m,n in [('idle','Pause'),('schedule','Automatique'),('diagnostic','Diagnostic')])+'</select></label><div class="days">')
        for key,label in zip(configuration.DAY_KEYS,DAYS):parts.append(switch(key,label,raw.get(key)))
        parts.append('</div><div class="fields">')
        for key,label in [('start','Semaine · début'),('end','Semaine · fin'),('saturday_start','Samedi · début'),('saturday_end','Samedi · fin'),('sunday_start','Dimanche · début'),('sunday_end','Dimanche · fin')]:parts.append(field(key,label,raw.get(key,''),'time'))
        parts.append(field('booking_days_ahead','Jours à l’avance',raw.get('booking_days_ahead',4),'number','min="1" max="4" required')+'</div><p class="muted">Modifie les futurs jours habituels, pas les réservations déjà soumises ni les horaires ajustés. <a href="'+e(url(ident,'places'))+'">Modifier les places favorites</a>.</p><button>Enregistrer la semaine habituelle</button></form></details></article>')
    elif tab=='places':
        parts.append(header('Places favorites','Ordre des alternatives et plans officiels.'))
        parts.append('<article><h2>Santé – CHU</h2><p>Le plan officiel est disponible dans Bookit. Aucun emplacement n’a été inventé.</p><a class="button secondary" target="_blank" rel="noopener noreferrer" href="https://img.lib.uliege.be/libcal/plans/sante-chu_2_1800x2547.jpg">Ouvrir le plan officiel</a><p><a href="https://bookit.lib.uliege.be/spaces?gid=1504&amp;lid=878" target="_blank" rel="noopener noreferrer">Voir la grille officielle</a></p>')
        parts.append('<p><a href="https://bookit.lib.uliege.be/seats?gid=8968&amp;lid=966" target="_blank" rel="noopener noreferrer">Léon Graulich : plan et disponibilités</a></p></article>')
        parts.append('<article><h2>Préférences de ce compte</h2>'+form(csrf,'seats',ident)+field('seat_url','Place principale',raw.get('seat_url',''),extra='required')+seat_field('favorites','Alternatives ordonnées',', '.join(map(str,raw.get('favorites',[]))))+'<p class="muted">Place principale unique par compte, essayée en premier. Les alternatives sont essayées seulement si nécessaire ; elles ne peuvent pas prendre la place principale d’un autre compte ayant une demande simultanée. Jusqu’à 100 places au total.</p><button>Enregistrer</button></form></article>')
        parts.append('<article><h2>Disponibilité ponctuelle</h2><p class="muted">Consultation unique des places favorites pour un créneau complet, sans réservation ni blocage de place. Une consultation maximum par minute pour l’installation.</p>'+form(csrf,'availability',ident)+'<div class="fields">'+field('date','Jour',today,'date','required')+field('start','Début','','time','required')+field('end','Fin','','time','required')+'</div><button>Consulter</button></form>')
        snapshot=root/'availability.json'
        try:
            if snapshot.is_symlink() or snapshot.stat().st_size>32768:raise ValueError('snapshot')
            data=json.loads(snapshot.read_text());parts.append('<p class="muted">Dernière consultation : '+e(data['observed'])+' · '+e(data['date'])+' · '+e(data['start'])+' – '+e(data['end'])+'</p>')
            for row in data['seats']:parts.append('<div class="line"><strong>#'+e(row['seat'])+'</strong><span>'+e({'free':'Créneau intégral disponible','not_fully_available':'Créneau incomplet ou indisponible','unknown':'Réponse non vérifiée'}.get(row['state'],'Inconnu'))+'</span></div>')
        except (OSError,ValueError,KeyError,TypeError):pass
        parts.append('</article>')
    elif tab=='accounts':
        parts.append(header('Comptes','Administration locale. Un compte Bookit par étudiant, avec son accord.'))
        for item in items:
            parts.append('<article><h2>'+e(item['label'])+(' · prioritaire' if item['owner'] else '')+'</h2>'+form(csrf,'identity',item['id'])+field('label','Nom affiché',item['label'],extra='required')+field('username','Identifiant ULiège',item['raw'].get('username',''),extra='required')+field('seat_url','Place principale (unique)',item['raw'].get('seat_url',''),extra='required')+field('password','Nouveau mot de passe (vide = inchangé)','','password','autocomplete="new-password"')+switch('consent_reviewed','Le titulaire a accepté le consentement officiel',item['raw'].get('consent_reviewed'))+'<button>Enregistrer le compte</button></form></article>')
        parts.append('<article><h2>Ajouter un compte</h2>'+form(csrf,'identity','')+field('label','Nom affiché',extra='required')+field('username','Identifiant ULiège',extra='required')+field('seat_url','Place principale (ID ou lien, unique)',extra='required')+field('password','Mot de passe','','password','required autocomplete="new-password"')+switch('consent_reviewed','Le titulaire a accepté le consentement officiel')+'<button>Ajouter en pause</button></form></article>')
    elif tab=='settings':
        parts.append(header('Réglages','Réservations, présence, import centralisé et Home Assistant.'))
        parts.append('<article><h2>Réservation automatique · tous les comptes</h2>'+form(csrf,'booking_trigger',ident)+field('trigger','Première interrogation (heure : minute : seconde)',store.booking_trigger(),'time','step="1" min="21:00:00" required')+'<p class="muted">Heure commune du planning récurrent, y compris les horaires ajustés du calendrier. Les demandes immédiates ne dépendent pas de cette heure.</p><button>Enregistrer pour tous les comptes</button></form></article>')
        parts.append('<article><h2>Opérations simultanées · tous les comptes</h2>'+form(csrf,'booking_concurrency',ident)+field('concurrency','Nombre maximal d’opérations',store.booking_concurrency(),'number','min="1" max="'+str(accounts.MAX_CONCURRENCY)+'" step="1" required')+'<p class="muted">Moteur HTTPS asynchrone. Limite locale ; les quotas et refus de Bookit restent applicables. Valeur par défaut : 4.</p><button>Enregistrer pour tous les comptes</button></form></article>')
        source=raw.get('location_mode','gps')
        parts.append('<article><h2>Check-in automatique</h2>'+form(csrf,'presence',ident)+switch('auto_checkin','Activer le check-in automatique',raw.get('auto_checkin'))+'<label>Source de localisation<select name="location_mode">'+''.join(f'<option value="{m}" {"selected" if source==m else ""}>{n}</option>' for m,n in [('gps','GPS Home Assistant'),('fixed','Coordonnées de la bibliothèque réservée')])+'</select></label>'+field('location_entity','Entité device_tracker (GPS)',raw.get('location_entity',''))+'<p class="muted">GPS : position récente dans le périmètre réservé. Fixe : référence de l’implantation réservée, sans mesure de présence ; utiliser uniquement si vous êtes réellement sur place. Le check-out reste sur le portail officiel.</p><button>Enregistrer</button></form></article>')
        parts.append('<article><h2>Implantations et zones GPS</h2><p class="muted">ID de bibliothèque (lid) du site officiel. Une référence par bibliothèque : zone de contrôle GPS et coordonnées utilisées en mode fixe. Implantation inconnue = aucun check-in automatique.</p>')
        for lid,site in store.catalogue().items():parts.append('<div class="line"><strong>'+e(site['name'])+'</strong><small>lid '+e(lid)+' · '+e(site['latitude'])+', '+e(site['longitude'])+' · rayon '+e(site['radius'])+' m</small></div>')
        parts.append(form(csrf,'library',ident)+field('lid','Identifiant Bookit',extra='required')+field('name','Nom exact dans les e-mails',extra='required')+'<div class="fields">'+field('lat','Latitude du site',kind='number',extra='step="any" required')+field('lon','Longitude du site',kind='number',extra='step="any" required')+field('radius','Rayon (m)',120,'number','min="25" max="500" required')+'</div><button>Ajouter / mettre à jour</button></form></article>')
        sync=store.mail_sync_config()
        parts.append('<article><h2>Import IMAP direct · tous les comptes</h2><p class="muted">Une seule boîte Gmail, en lecture seule. Les confirmations et annulations sont attribuées par date, lieu, place et horaires. Aucun identifiant d’intégration Home Assistant ni template nécessaire.</p>'
                     +('' if sync.get('enabled') else '<p class="notice">Configurez et activez cette boîte pour recevoir automatiquement les codes et références d’annulation.</p>')
                     +form(csrf,'mail_sync',ident)+switch('enabled','Activer l’import IMAP direct',sync.get('enabled'))
                     +field('email','Adresse Gmail',sync.get('email',''),'email')+field('folder','Dossier IMAP exact',sync.get('folder','Bookit'))
                     +field('password','Mot de passe d’application Gmail (vide = conserver)',kind='password',extra='autocomplete="new-password"')
                     +switch('forwarded','Autoriser les mails transférés du dossier de confiance',store.setting('mail_forwarded')=='on')
                     +'<button>Enregistrer</button></form>'
                     +(sync_button(ident,csrf) if sync.get('enabled') and getattr(coord,'mail_sync',None) else '')
                     +'</article>')
        parts.append('<article><h2>Home Assistant · MQTT</h2>'+form(csrf,'settings',ident)+switch('mqtt','Publier les capteurs MQTT',store.setting('mqtt')=='on')+'<button>Enregistrer</button></form></article>')

    else:
        parts.append(header('Diagnostics','Rapports et temps de réponse — aucune donnée de session.'))
        parts.append(watch_diagnostics(ident,root,now))
        parts.append(recovery_panel(root,now))
        parts.append(incidents_panel(store,items,ident,now,csrf=csrf))
        parts.append('<article><h2>Exporter les diagnostics</h2><p>Tous les rapports conservés de tous les comptes, séparés par compte dans une seule archive. Ni identifiants de connexion, ni fichiers de codes, ni sessions.</p><a class="button secondary" href="./?export=reports">Télécharger tous les diagnostics (ZIP)</a></article>')
        parts.append(imap_panel(store,coord,ident,csrf))
        parts.append(mail_audit_panel(store,items))
        parts.append('<article><details><summary><strong>Historique des rapports · compte sélectionné</strong></summary>')
        for p in sorted((root/'reports').glob('*.json'),reverse=True)[:30]:
            if not report_web.valid_report_name(p.name):continue
            r=report_web.read_report(p)
            if r:
                try:s=report_web.summarize(r)
                except (ValueError,TypeError,KeyError):continue
                parts.append(f'<div class="day-action"><div class="line"><strong>{e(s["label"])}</strong><span>{e(s["time"])}</span><a href="./?{e(urlencode({"account":ident,"report":p.name}))}">JSON</a></div><div class="fields"><p>Total : {e(report_web.duration(s["duration"]))}</p><p>HTTP : {e(report_web.duration(s["http_ms"]))}</p><p>Écritures : {e(report_web.duration(s["checkpoint_ms"]))}</p></div></div>')
                if s.get('adjustment'):
                    adj=s['adjustment']
                    parts.append('<p class="muted">Horaires ajustés à la grille : '+e(adj.get('requested_start'))+' – '+e(adj.get('requested_end'))+' → '+e(adj.get('start'))+' – '+e(adj.get('end'))+'</p>')
                if r.get('mode')=='watch':
                    scan=next((x for x in r['events'] if x.get('test')=='watch_scan'),None)
                    if scan and scan.get('observations'):
                        parts.append('<details class="day-action"><summary>Détail des passages</summary>'+''.join('<p>'+e(str(x['pass'])+' · '+report_web.date_label(x['started_at'])+' · '+watch_v1.LABELS.get(x['reason'],x['reason'])+' · '+str(len(x['states']))+' place(s) consultée(s)')+'</p>' for x in scan['observations'])+'</details>')

        parts.append('</details></article>')

    parts.append('<footer>Bookit Auto · Bêta locale · Vérifier les résultats incertains sur le site officiel.</footer></main></body></html>');return ''.join(parts).encode()

def mutate(store,coord,f):
    ident=f.get('account','');a=next((x for x in store.list() if x['id']==ident),None);action=f['action'];raw=dict(a['raw']) if a else dict(accounts.DEFAULT)
    if action=='identity':
        if ident and not a:raise ValueError('account')
        raw.update(username=f['username'].strip(),consent_reviewed=f.get('consent_reviewed')=='1')
        if 'seat_url' in f:raw['seat_url']=f['seat_url']
        elif not ident:raise ValueError('primary_required')
        if f.get('password'):raw['password']=f['password']
        if not raw.get('password'):raise ValueError('password')
        return coord.save(ident,f['label'],f.get('email',a['email'] or '' if a else ''),raw),'accounts'
    if a is None:raise ValueError('account')
    if action in ('incident_dismiss','incidents_dismiss_all'):
        tab=f.get('return_tab','diagnostics')
        if tab not in ('home','diagnostics'):raise ValueError('tab')
        if action=='incident_dismiss':
            target=f['incident_account']
            if not any(x['id']==target for x in store.list()):raise ValueError('account')
            report_web.dismiss_incident(store.root_for(target),f['report'])
        else:
            for account in store.list():report_web.dismiss_all_incidents(store.root_for(account['id']))
        return ident,tab

    if action=='watch_start':
        coord.start_watch(ident,f['date'],f['earliest'],f['latest'],f['end'],f.get('seats',''),opening=f.get('opening',watch_v1.DEFAULT_OPENING));return ident,'planning'
    if action=='watch_update':
        coord.update_watch(ident,f['date'],f['earliest'],f['latest'],f['end'],f.get('seats',''),f['opening'],watch_id=f['watch_id']);return ident,'planning'
    if action=='watch_stop':
        coord.stop_watch(ident,f['date'],watch_id=f['watch_id']);return ident,'planning'
    if action=='watch_restart':
        coord.restart_watch(ident,f['date'],f['earliest'],f['latest'],f['end'],f.get('seats',''),f['opening'],f['watch_id']);return ident,'planning'
    if action=='watch_delete':
        coord.delete_watch(ident,f['date'],f['watch_id']);return ident,'planning'
    if action=='book_now':
        coord.book_now(ident,f['date'],f['start'],f['end'],f.get('seats',''));return ident,'planning'
    if action=='checkout_booking':
        if f.get('confirm_checkout')!='1' or f.get('booking_id','')[:10]!=f.get('date'):raise ValueError('checkout_unavailable')
        coord.checkout_booking(ident,f['booking_id']);return ident,'planning'
    if action=='cancel_booking':
        if f.get('confirm_cancel')!='1' or f.get('booking_id','')[:10]!=f.get('date'):raise ValueError('cancellation_unavailable')
        coord.cancel_booking(ident,f['booking_id']);return ident,'planning'
    if action=='cancel_now':
        coord.cancel_now(ident,f['date']);return ident,'planning'
    if action=='availability':
        coord.availability(ident,f['date'],f['start'],f['end']);return ident,'places'
    if action=='library':
        rows=store.catalogue();rows[f['lid']]={'name':f['name'],'latitude':float(f['lat']),'longitude':float(f['lon']),'radius':float(f['radius'])}
        with coord.lock:
            if coord.active:raise ValueError('account_busy')
            store.set_setting('libraries',json.dumps(libraries.validate(rows),ensure_ascii=False))
        return ident,'settings'
    if action=='booking_concurrency':
        with coord.lock:
            if coord.active:raise ValueError('account_busy')
            store.set_booking_concurrency(f['concurrency'])
        return ident,'settings'
    if action=='booking_trigger':
        with coord.lock:
            if coord.active:raise ValueError('account_busy')
            store.set_booking_trigger(f['trigger'])
            now=datetime.now(configuration.TZ)
            for account in store.list():
                try:cfg=accounts.validate(account['raw'])
                except ValueError:continue
                recovery.cancel_changed(store.root_for(account['id']),cfg,now)
        return ident,'settings'
    if action=='mail_sync':
        store.set_mail_sync(f.get('enabled')=='1',f.get('email',''),f.get('password',''),f.get('folder','Bookit'),f.get('forwarded')=='1')
        service=getattr(coord,'mail_sync',None)
        if service:service.request()
        return ident,'settings'
    if action=='mail_sync_now':
        service=getattr(coord,'mail_sync',None)
        if not service or not store.mail_sync_config().get('enabled'):raise ValueError('mail_sync_disabled')
        service.request();return ident,'diagnostics'
    if action=='settings':
        store.set_setting('mqtt','on' if f.get('mqtt')=='1' else 'off');return ident,'settings'
    if action=='plan':
        for k in ('mode','start','end','saturday_start','saturday_end','sunday_start','sunday_end'):raw[k]=f[k]
        if 'seat_url' in f:raw['seat_url']=f['seat_url']
        if 'favorites' in f:raw['favorites']=seat_resolver.tokens(f['favorites'])
        raw.update({k:f.get(k)=='1' for k in configuration.DAY_KEYS});raw['booking_days_ahead']=int(f['booking_days_ahead'])
        if raw.get('migration_notice')=='review_required':raw.pop('migration_notice',None)
        tab='planning'
    elif action=='seats':
        raw['seat_url']=f['seat_url'];raw['favorites']=seat_resolver.tokens(f.get('favorites',''));tab='places'
    elif action in ('calendar_seats_save','calendar_seats_reset'):
        now=datetime.now(configuration.TZ);day=date.fromisoformat(f['date']);ds=day.isoformat()
        cfg=accounts.validate(raw);root=store.root_for(ident)
        if ident in coord.active or not calendar_v1.seats_editable(day,cfg,now):raise ValueError('calendar_locked')
        pending=recovery.pending(cfg,root,now)
        if pending and pending[3]['intent']['date']==ds:raise ValueError('calendar_locked')
        rows=dict(raw.get('date_seats',{}))
        if action=='calendar_seats_save':rows[ds]=seat_resolver.parse_seats(f['seats'])
        else:rows.pop(ds,None)
        raw['date_seats']=rows;tab='planning'
    elif action in ('calendar_save','calendar_reset','edit_job_hours'):
        now=datetime.now(configuration.TZ);day=date.fromisoformat(f['date']);ds=day.isoformat()
        cfg=accounts.validate(raw);root=store.root_for(ident)
        if ident in coord.active or abs((day-now.date()).days)>366:raise ValueError('calendar_locked')
        if action=='edit_job_hours':
            jobs=list(raw.get('scheduled_jobs',[]));i=int(f['index'])
            if not 0<=i<len(jobs) or jobs[i]['date']!=ds:raise ValueError('index')
            job=job_plan.parse([jobs[i]],configuration.TZ)[0]
            if not calendar_v1.editable_job(job,root,now):raise ValueError('calendar_locked')
            jobs[i]={**jobs[i],'start':f['start'],'end':f['end']}
            raw['scheduled_jobs']=jobs
        else:
            if not calendar_v1.editable(day,cfg,root,now) or any(j['day']==day for j in cfg['jobs']):raise ValueError('calendar_locked')
            rows=dict(raw.get('date_overrides',{}))
            if action=='calendar_save':rows[ds]={'start':f['start'],'end':f['end']}
            else:rows.pop(ds,None)
            raw['date_overrides']=rows
            raw['skip_dates']=[d for d in raw.get('skip_dates',[]) if d!=ds]
        tab='planning'
    elif action in ('skip','unskip'):
        day=date.fromisoformat(f['date']).isoformat();dates=set(raw.get('skip_dates',[]))
        if action=='skip':
            if day<datetime.now(configuration.TZ).date().isoformat():raise ValueError('past_date')
            dates.add(day)
        else:dates.discard(day)
        raw['skip_dates']=sorted(dates);tab='planning'
    elif action=='job':
        raw['scheduled_jobs']=[*raw.get('scheduled_jobs',[]),{k:f[k] for k in ('at','date','start','end','seats')}];tab='planning'
        if datetime.fromisoformat(f['at']).replace(tzinfo=configuration.TZ)<=datetime.now(configuration.TZ):raise ValueError('past_job')
    elif action=='remove_job':
        jobs=list(raw.get('scheduled_jobs',[]));i=int(f['index'])
        if not 0<=i<len(jobs) or f.get('date') and jobs[i]['date']!=f['date']:raise ValueError('index')
        if f.get('calendar')=='1' and not calendar_v1.editable_job(job_plan.parse([jobs[i]],configuration.TZ)[0],store.root_for(ident),datetime.now(configuration.TZ)):raise ValueError('calendar_locked')
        jobs.pop(i);raw['scheduled_jobs']=jobs;tab='planning'
    elif action=='presence':
        source=f.get('location_mode','gps')
        raw.update(location_mode=source,location_entity=f.get('location_entity',''),auto_checkin=f.get('auto_checkin')=='1')
        raw.pop('migration_notice',None);tab='settings'
    elif action in ('code','delete_code'):
        with coord.lock:
            if ident in coord.active:raise ValueError('account_busy')
            if action=='delete_code':
                if f.get('confirm_delete')!='1':raise ValueError('confirm_delete')
                code=''
            else:
                code=f['code'].strip()
                if not code:raise ValueError('empty_code')
            booking_history.set_code(store.root_for(ident),{'csrf':[f['csrf']],'date':[f['date']],'code':[code],**({'booking_id':[f['booking_id']]} if f.get('booking_id') else {})})
            if code:coord.last_check.pop(ident,None)
        return ident,'planning' if f.get('calendar')=='1' else 'home'
    else:raise ValueError('action')
    coord.save(ident,a['label'],a['email'] or '',raw);return ident,tab

def handler(store,coord,trusted_ip='172.30.32.2'):
    csrf=secrets.token_urlsafe(32)
    exporting=threading.BoundedSemaphore(1)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def reply(self,status,data=b'',content='text/plain; charset=utf-8',location=None,attachment=None):
            streamed=not isinstance(data,bytes)
            size=data.seek(0,2) if streamed else len(data)
            if streamed:data.seek(0)
            self.send_response(status);self.send_header('Content-Type',content);self.send_header('Content-Length',str(size));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'")
            if location:self.send_header('Location',location)
            if attachment:self.send_header('Content-Disposition','attachment; filename="'+attachment+'"')
            self.end_headers()
            if streamed:shutil.copyfileobj(data,self.wfile,1024*1024)
            else:self.wfile.write(data)
        def do_GET(self):
            if self.client_address[0]!=trusted_ip:return self.reply(403,b'Forbidden')
            p=urlsplit(self.path);q=parse_qs(p.query);ident=q.get('account',['owner'])[0];tab=q.get('tab',['home'])[0]
            if p.path!='/':return self.reply(404,b'Not found')
            if q.get('export')==['reports']:
                if not exporting.acquire(blocking=False):return self.reply(503,b'Export already in progress')
                try:
                    # Build on temporary storage, not in application RAM or the persistent data directory.
                    try:archive=tempfile.TemporaryFile(mode='w+b')
                    except OSError:return self.reply(503,b'Export unavailable')
                    with archive:
                        try:report_web.write_all_reports(store,archive)
                        except (ValueError,OSError,sqlite3.Error):return self.reply(503,b'Export unavailable')
                        name='bookit-diagnostics-'+datetime.now(configuration.TZ).strftime('%Y%m%d-%H%M%S')+'.zip'
                        return self.reply(200,archive,'application/zip',attachment=name)
                finally:exporting.release()
            if 'report' in q:
                name=q['report'][0]
                if not report_web.valid_report_name(name) or not any(a['id']==ident for a in store.list()):return self.reply(404,b'Not found')
                path=store.root_for(ident)/'reports'/name
                if not report_web.read_report(path):return self.reply(404,b'Not found')
                return self.reply(200,path.read_bytes(),'application/json')
            try:return self.reply(200,render(store,coord,ident,tab if tab in ('home','planning','places','accounts','settings','diagnostics') else 'home',csrf,{'duplicate_day_primary':'Cette place principale est déjà prévue pour un autre compte sur un créneau chevauchant.','calendar_locked':'Modification impossible pendant une réservation ou sa reprise, ou pour une date passée.','ok':'Modification enregistrée','queued':'Demande enregistrée. Le lancement est imminent ; la confirmation apparaîtra dans le calendrier.','error':'Modification refusée : vérifier les champs ou attendre la fin de l’opération.', 'mail_sync_requested':'Synchronisation demandée (après la fenêtre de réservation ou le délai de reprise si nécessaire).', 'checkout_started':'Check-out demandé. Actualisez le calendrier pour voir le résultat.', 'checkout_unavailable':'Check-out impossible : vérifiez le code, la réservation en cours ou son état précédent.', 'cancellation_started':'Annulation demandée. Actualisez le calendrier pour voir le résultat.', 'cancellation_unavailable':'Annulation impossible : vérifiez la réservation, son lien et son horaire.', 'instant_closed':'Cette date n’est pas ouverte à la réservation immédiate.', 'instant_interval':'Le créneau ne doit pas être terminé ni avoir commencé depuis 30 minutes ou plus.', 'recovery_near':'Une demande est déjà en cours ou en attente de reprise.', 'schedule_near':'Le déclenchement automatique est proche ; réessayez après celui-ci.', 'account_busy':'Le compte est occupé.','watch_exists':'Une surveillance est déjà active ou son état doit être vérifié. Arrêtez-la avant une nouvelle demande.','watch_interval':'Choisissez une plage non expirée : fin au moins 30 minutes après le dernier début et première vérification avant l’échéance.', 'watch_saved':'Surveillance enregistrée. Consultez la prochaine vérification dans le calendrier.', 'watch_updated':'Surveillance modifiée et enregistrée.', 'watch_stopped':'Surveillance arrêtée.', 'watch_restarted':'Surveillance réactivée. Les nouveaux paramètres sont enregistrés.', 'watch_deleted':'Surveillance supprimée du calendrier. Les journaux sont conservés.', 'incident_cleared':'Alerte effacée. Rapport conservé.', 'incidents_cleared':'Alertes effacées pour tous les comptes. Rapports conservés.', 'watch_stale':'La surveillance a changé depuis l’affichage. Actualisez le calendrier.', 'invalid_favorites':'Indiquez entre 1 et 100 places au total.', 'duplicate_seats':'La liste contient des IDs en double.', 'duplicate_primary':'Cette place principale est déjà affectée à un autre compte. Choisissez une place principale différente.', 'primary_required':'Renseignez une place principale unique pour le nouveau compte.', 'invalid_seat_url':'ID ou lien de place invalide.', 'consent_required':'Compte ou consentement incomplet.'}.get(q.get('notice',[''])[0],''),q.get('day',[None])[0]),'text/html; charset=utf-8')
            except (ValueError,OSError,sqlite3.Error):return self.reply(503,b'Local state unavailable')
        def do_POST(self):
            if self.client_address[0]!=trusted_ip:return self.reply(403,b'Forbidden')
            if urlsplit(self.path).path!='/':return self.reply(404,b'Not found')
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=32768 or self.headers.get_content_type()!='application/x-www-form-urlencoded':raise ValueError('body')
                q=parse_qs(self.rfile.read(n).decode(),keep_blank_values=True,max_num_fields=100)
                if any(len(v)!=1 for v in q.values()):raise ValueError('duplicates')
                f={k:v[0] for k,v in q.items()}
                if not hmac.compare_digest(f.get('csrf',''),csrf):return self.reply(403,b'Forbidden')
                with coord.lock:ident,tab=mutate(store,coord,f)
                extra={'day':f['date']} if tab=='planning' and (f['action'] in ('calendar_seats_save','calendar_seats_reset','calendar_save','calendar_reset','edit_job_hours','book_now','checkout_booking','cancel_booking','cancel_now','watch_start','watch_update','watch_stop','watch_restart','watch_delete') or f.get('calendar')=='1') else {}
                return self.reply(303,location=url(ident,tab,notice={'mail_sync_now':'mail_sync_requested','book_now':'queued','checkout_booking':'checkout_started','cancel_booking':'cancellation_started','watch_start':'watch_saved','watch_update':'watch_updated','watch_stop':'watch_stopped','watch_restart':'watch_restarted','watch_delete':'watch_deleted','incident_dismiss':'incident_cleared','incidents_dismiss_all':'incidents_cleared'}.get(f['action'],'ok'),**extra)+('#calendar' if extra else ''))
            except (ValueError,KeyError,TypeError,OSError,sqlite3.Error) as exc:
                if 'f' in locals() and f.get('action') in ('book_now','checkout_booking','cancel_booking','cancel_now','calendar_seats_save','calendar_seats_reset','calendar_save','calendar_reset','edit_job_hours','watch_start','watch_update','watch_stop','watch_restart','watch_delete') and f.get('date'):
                    code=str(exc) if isinstance(exc,ValueError) and str(exc) in ('checkout_unavailable','cancellation_unavailable','instant_closed','instant_interval','recovery_near','schedule_near','account_busy','consent_required','watch_exists','watch_stale','watch_interval','invalid_favorites','duplicate_seats','invalid_seat_url','duplicate_day_primary','calendar_locked') else 'error'
                    return self.reply(303,location=url(f.get('account','owner'),'planning',day=f['date'],notice=code)+'#calendar')
                if 'f' in locals() and f.get('action') in ('incident_dismiss','incidents_dismiss_all'):
                    return self.reply(303,location=url(f.get('account','owner'),'home' if f.get('return_tab')=='home' else 'diagnostics',notice='error'))
                if 'f' in locals() and f.get('action') in ('mail_sync','mail_sync_now'):
                    return self.reply(303,location=url(f.get('account','owner'),'settings',notice='error'))
                if 'f' in locals() and f.get('action')=='seats':
                    code=str(exc) if isinstance(exc,ValueError) and str(exc) in ('invalid_favorites','duplicate_seats','invalid_seat_url','duplicate_primary','duplicate_day_primary') else 'error'
                    return self.reply(303,location=url(f.get('account','owner'),'places',notice=code))
                if 'f' in locals() and f.get('action')=='identity':
                    code=str(exc) if isinstance(exc,ValueError) and str(exc) in ('duplicate_primary','duplicate_day_primary','primary_required','duplicate_seats','invalid_seat_url') else 'error'
                    return self.reply(303,location=url(f.get('account') or 'owner','accounts',notice=code))
                return self.reply(303,location=url('owner','home',notice='error'))
    return Handler

def start(store,coord):
    server=ThreadingHTTPServer(('0.0.0.0',8099),handler(store,coord));server.serve_forever()

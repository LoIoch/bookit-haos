"""Optional HA MQTT Discovery through authenticated Supervisor Core API.
No broker password in application; no commands or sensitive attributes published.
"""
import os,json,time,threading,requests
from datetime import datetime
import booking_history,checkin,haos,accounts,mail_import
from persistence import exists

def messages(a,root,now):
    ident=a['id'];base='bookit_auto/'+ident;device={'identifiers':['bookit_auto_'+ident],'name':'Bookit '+a['label'],'manufacturer':'Bookit Auto'}
    rows=booking_history.read(root);today=now.date().isoformat();row=booking_history.by_day(root,rows).get(today)
    cancelled=bool(row and booking_history.released(root,row))
    checkout=booking_history.checkout_state(root,row) if row else None
    current=False;finished=False
    if row:
        try:current=checkin.local_time(row,'start')<=now<checkin.local_time(row,'end');finished=now>=checkin.local_time(row,'end')
        except (ValueError,KeyError,TypeError):pass
    state='Libérée (check-out)' if checkout=='confirmed' else 'Check-out incertain' if checkout in ('sending','unknown') else 'Annulée' if cancelled else ('Incertaine' if row and row['state']!='confirmed' else ('Terminée' if finished else 'Confirmée' if row else 'Aucune'))
    seat=(mail_import.KNOWN.get(row['seat_id'],str(row['seat_id'])) if row.get('lid') in (None,878) else str(row['seat_id'])) if current and row and not cancelled and checkout not in ('sending','unknown') and row['state']=='confirmed' else '—'
    ci=checkin.stored_state(root,row) if row and not cancelled else None
    try:plans=haos.public_status(accounts.validate(a['raw']),root)['plans']
    except (ValueError,KeyError):plans=[]
    values={'seat':('Place du jour',seat),'state':('Réservation',state),'checkin':('Check-in',ci or 'Non confirmé'),'next':('Prochaine action',plans[0]['opening'] if plans else '—')}
    for key,(name,value) in values.items():
        topic=f'{base}/{key}'
        conf={'name':name,'unique_id':f'bookit_auto_{ident}_{key}','state_topic':topic,'device':device,'expire_after':150,'icon':'mdi:book-clock-outline'}
        yield f'homeassistant/sensor/bookit_auto_{ident}/{key}/config',json.dumps(conf),True
        yield topic,value,False

def run(store,stop):
    token=os.environ.get('SUPERVISOR_TOKEN')
    if not token:return
    with requests.Session() as s:
        s.trust_env=False
        while not stop.is_set():
            if store.setting('mqtt')=='on':
                try:
                    for a in store.list():
                        for topic,payload,retain in messages(a,store.root_for(a['id']),datetime.now(accounts.configuration.TZ)):
                            r=s.post('http://supervisor/core/api/services/mqtt/publish',json={'topic':topic,'payload':payload,'retain':retain,'qos':1},headers={'Authorization':'Bearer '+token},timeout=(3,5),allow_redirects=False)
                            r.raise_for_status()
                except (requests.RequestException,ValueError,OSError):print('MQTT : publication indisponible',flush=True)
            stop.wait(60)

def start(store,stop):threading.Thread(target=run,args=(store,stop),daemon=True,name='bookit-mqtt').start()

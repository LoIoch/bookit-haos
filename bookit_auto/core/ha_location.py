"""Read a configured HA GPS device or fixed coordinates. No writes or coordinates in logs."""
from dataclasses import dataclass
from datetime import datetime
import math, os, re
import requests

ENTITY = re.compile(r'device_tracker\.[a-z0-9_]+')
API = 'http://supervisor/core/api/states/'
# Public reference point for the CHU, not a substitute for an observed position.
CHU = (50.572453, 5.566971)
MAX_AGE = 120
MAX_ACCURACY = 50
RADIUS = 120  # Local conservative policy; not a claim about Bookit's geofence.

@dataclass(frozen=True)
class Position:
    latitude: float
    longitude: float
    accuracy: float
    observed: datetime

def number(v, lower, upper):
    if type(v) not in (int,float) or not math.isfinite(v) or not lower <= v <= upper:
        raise ValueError('invalid_position')
    return float(v)

def distance(lat,lon,center=CHU):
    a,b=map(math.radians,(lat,center[0])); dlon=math.radians(lon-center[1]); dlat=a-b
    h=math.sin(dlat/2)**2+math.cos(a)*math.cos(b)*math.sin(dlon/2)**2
    return 6371000*2*math.asin(math.sqrt(min(1,max(0,h))))

def assess(payload,entity,now,center=CHU,radius=RADIUS):
    try:
        if payload['entity_id']!=entity or payload['state'] in ('unknown','unavailable'):
            return 'location_unavailable',None
        a=payload['attributes']
        if a.get('source_type')!='gps':return 'location_not_gps',None
        lat=number(a['latitude'],-90,90);lon=number(a['longitude'],-180,180)
        accuracy=number(a['gps_accuracy'],0.01,100000)
        observed=datetime.fromisoformat(payload['last_updated'])
        if observed.utcoffset() is None or now.utcoffset() is None:return 'location_invalid',None
        age=now.timestamp()-observed.timestamp()
        if not 0<=age<=MAX_AGE:return 'location_stale',None
        if accuracy>MAX_ACCURACY:return 'location_inaccurate',None
        if distance(lat,lon,center)+accuracy>radius:return 'location_outside',None
        return 'location_ready',Position(lat,lon,accuracy,observed)
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):return 'location_invalid',None

def read(entity,now,center=CHU,radius=RADIUS):
    if not isinstance(entity,str) or not ENTITY.fullmatch(entity):return 'location_not_configured',None
    token=os.environ.get('SUPERVISOR_TOKEN')
    if not token:return 'location_api_unavailable',None
    try:
        with requests.Session() as s:
            s.trust_env=False
            r=s.get(API+entity,headers={'Authorization':'Bearer '+token,'Accept':'application/json'},timeout=(3,5),allow_redirects=False)
            if r.status_code!=200:return 'location_api_unavailable',None
            return assess(r.json(),entity,now,center,radius)
    except (requests.RequestException,ValueError):return 'location_api_unavailable',None


@dataclass(frozen=True)
class FixedCoordinates:
    latitude: float
    longitude: float


def read_source(config, now, center=CHU, radius=RADIUS):
    """A configured reference is not an observed GPS position."""
    if isinstance(config, str):  # compatibility with the 0.7.2 API
        return read(config, now)
    if config.get('location_mode', 'gps') == 'gps':
        return read(config.get('location_entity', ''), now, center, radius)
    if config.get('location_mode') != 'fixed':
        return 'location_invalid', None
    try:
        lat = number(config['fixed_latitude'], -90, 90)
        lon = number(config['fixed_longitude'], -180, 180)
    except (ValueError, KeyError, TypeError):
        return 'location_invalid', None
    if distance(lat, lon, center) > radius:
        return 'location_outside', None
    return 'location_fixed_ready', FixedCoordinates(lat, lon)

"""Catalogue of explicitly configured Bookit location IDs and real GPS geofences."""
import re,math
import ha_location
DEFAULT={'878':{'name':'Santé – CHU','latitude':ha_location.CHU[0],'longitude':ha_location.CHU[1],'radius':ha_location.RADIUS}}

def validate(rows):
    if not isinstance(rows,dict) or len(rows)>30:raise ValueError('invalid_catalogue')
    out={}
    for lid,row in rows.items():
        if not re.fullmatch(r'[1-9]\d{0,8}',lid) or not isinstance(row,dict):raise ValueError('invalid_library')
        name=row['name'].strip()
        if not 1<=len(name)<=100:raise ValueError('invalid_library_name')
        lat=ha_location.number(row['latitude'],-90,90);lon=ha_location.number(row['longitude'],-180,180);radius=ha_location.number(row['radius'],25,500)
        out[lid]={'name':name,'latitude':lat,'longitude':lon,'radius':radius}
    return out

def location(row,catalogue):
    lid=row.get('lid')
    if lid is None and row.get('seat_id') in (159820,159821):lid=878
    return catalogue.get(str(lid))

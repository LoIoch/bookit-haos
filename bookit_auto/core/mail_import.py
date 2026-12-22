"""Shared Bookit mail metadata; no Home Assistant IMAP integration."""
import re
from zoneinfo import ZoneInfo
from html import unescape

TZ = ZoneInfo('Europe/Brussels')
MONTHS = dict(zip('janvier février mars avril mai juin juillet août septembre octobre novembre décembre'.split(), range(1,13)))
LABEL = re.compile(r'\b[A-ZÉÈÊÀÛÎÇ]{2,20}-[0-9]{3}\b')
# Verified from the original reports.
KNOWN = {159820: 'ROUGE-059', 159821: 'ROUGE-060'}

def single(value):
    if not isinstance(value,str) or not 1<=len(value)<=2048:raise ValueError('invalid_field')
    return ' '.join(unescape(value).split())

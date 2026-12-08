"""Per-user Windows DPAPI credential storage. No extra dependencies or plaintext file."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
import getpass

USERNAME=''

def location():
    return Path(os.environ['LOCALAPPDATA'])/'MyUniCastToolkit'/'bookit-password.dpapi'

class BLOB(ctypes.Structure):
    _fields_=[('cbData',wintypes.DWORD),('pbData',ctypes.POINTER(ctypes.c_ubyte))]

def crypt(data, decrypt=False):
    if sys.platform!='win32': raise OSError('Windows only')
    buf=(ctypes.c_ubyte*len(data)).from_buffer_copy(data)
    src=BLOB(len(data),buf); dst=BLOB()
    dll=ctypes.WinDLL('crypt32',use_last_error=True)
    fn=dll.CryptUnprotectData if decrypt else dll.CryptProtectData
    fn.argtypes=[ctypes.POINTER(BLOB),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(BLOB)]
    fn.restype=wintypes.BOOL
    free=ctypes.WinDLL('kernel32',use_last_error=True).LocalFree
    free.argtypes=[ctypes.c_void_p];free.restype=ctypes.c_void_p
    try:
        if not fn(ctypes.byref(src),None,None,None,None,1,ctypes.byref(dst)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(dst.pbData,dst.cbData)
    finally:
        ctypes.memset(buf,0,len(data))
        if dst.pbData:
            ctypes.memset(dst.pbData,0,dst.cbData);free(dst.pbData)

def load():
    if sys.platform!='win32' or not location().is_file(): return None
    return crypt(location().read_bytes(),True).decode('utf-8')

def save(password):
    if sys.platform!='win32': return False
    p=location(); p.parent.mkdir(parents=True,exist_ok=True)
    temp=p.with_suffix('.tmp')
    try:
        temp.write_bytes(crypt(password.encode('utf-8')));os.replace(temp,p)
    finally:
        if temp.exists():temp.unlink()
    return True

def reset():
    if sys.platform=='win32':location().unlink(missing_ok=True)

class Credentials:
    def __init__(self): self.pending=None;self.source=None
    def __call__(self):
        try: pwd=load()
        except (OSError,ValueError):
            print('Coffre illisible. Lance RESET_IDENTIFIANTS.bat avant un nouveau test.');return None
        if pwd:
            self.source='saved';print('Mot de passe retrouve dans le coffre Windows.',flush=True);return USERNAME,pwd
        if sys.platform=='win32':
            import tkinter as tk
            from tkinter import simpledialog
            root=tk.Tk();root.withdraw()
            try: pwd=simpledialog.askstring('Bookit - configuration unique','Mot de passe ULiège (sera conserve localement après connexion réussie) :',show='*',parent=root)
            finally:root.destroy()
        else:pwd=getpass.getpass('Mot de passe ULiège : ')
        if not pwd:return None
        self.source='entered';self.pending=pwd
        return USERNAME,pwd
    def verified(self):
        if self.pending is None:return self.source=='saved'
        try:return save(self.pending)
        finally:self.pending=None
    def clear(self):self.pending=None

if __name__=='__main__':
    if sys.argv[1:]==['reset']:
        reset();print('Mot de passe local efface.')

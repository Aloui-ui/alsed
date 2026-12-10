#!/usr/bin/env python3
"""ALSED. Independent -- portable Python/SQLite backend, no third-party packages."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get('ALSED_DATA_DIR', ROOT / 'data')).resolve()
PUBLIC = ROOT / 'public'
PORT = int(os.environ.get('PORT', '8080'))
COOKIE = 'alsed_session'
MAX_BODY = 6 * 1024 * 1024
MUSCLES = {'Pectoraux', 'Dos', 'Epaules', 'Épaules', 'Biceps', 'Triceps', 'Abdominaux', 'Quadriceps', 'Ischio-jambiers', 'Fessiers', 'Mollets', 'Avant-bras'}
NUMERIC = {'calories':20000,'protein':1000,'carbs':2000,'fat':2000,'sugar':2000,'waterMl':10000,'creatineG':100,'caffeineMg':2000,'hours':24,'weightKg':500}
PROFILE = {'calories':2900,'protein':150,'carbs':395,'fat':80,'waterMl':2500,'creatineG':3,'sleepHours':8,'weightKg':72}
KINDS = {'meal','water','creatine','caffeine','sleep','weight'}
LOCK = threading.RLock()


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def date_valid(v):
    if not isinstance(v, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', v):
        return False
    try:
        y = date.fromisoformat(v).year
        return 2020 <= y <= 2100
    except ValueError:
        return False


@contextmanager
def conn():
    db = sqlite3.connect(DATA / 'alsed.sqlite', timeout=15)
    try:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA busy_timeout=10000')
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db():
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / 'photos').mkdir(exist_ok=True)
    with conn() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
        CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('owner','member')), created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS entries (id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            day TEXT NOT NULL, kind TEXT NOT NULL, label TEXT NOT NULL, payload TEXT NOT NULL,
            photo_name TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_entries_user_day ON entries(user_id,day);
        CREATE TABLE IF NOT EXISTS muscles (user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            day TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('training','rest')),
            muscles TEXT NOT NULL, duration INTEGER NOT NULL, effort INTEGER NOT NULL,
            note TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(user_id, day));
        CREATE TABLE IF NOT EXISTS profiles (user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS invites (code_hash TEXT PRIMARY KEY, email TEXT NOT NULL,
            expires_at INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0);
        ''')


def hash_password(p):
    salt = os.urandom(16)
    k = hashlib.scrypt(p.encode('utf8'), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return 'scrypt$' + base64.b64encode(salt).decode() + '$' + base64.b64encode(k).decode()


def check_password(p, encoded):
    try:
        typ, s, h = encoded.split('$')
        if typ != 'scrypt':
            return False
        key = hashlib.scrypt(p.encode('utf8'), salt=base64.b64decode(s), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(key, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def scrub_entry(row):
    payload = json.loads(row['payload'])
    return {'id':row['id'],'kind':row['kind'],'day':row['day'],'label':row['label'],
        'createdAt':row['created_at'],'updatedAt':row['updated_at'],
        'photoUrl':('/api/photos/'+row['id']) if row['photo_name'] else None, **payload}


def validate_entry(body, existing=None):
    if not isinstance(body, dict):
        raise ValueError('Formulaire invalide.')
    kind = (existing['kind'] if existing else body.get('kind'))
    if kind not in KINDS:
        raise ValueError('Type de suivi non reconnu.')
    day = body.get('day', existing['day'] if existing else None)
    if not date_valid(day):
        raise ValueError('Date invalide.')
    label = body.get('label', existing['label'] if existing else '')
    if not isinstance(label, str) or not (1 <= len(label.strip()) <= 160):
        raise ValueError('Le libellé doit contenir 1 à 160 caractères.')
    previous = json.loads(existing['payload']) if existing else {}
    result = previous.copy()
    for key in ('note', 'quality'):
        if key in body:
            if not isinstance(body[key], str) or len(body[key]) > (2000 if key == 'note' else 30):
                raise ValueError(key + ' invalide.')
            result[key] = body[key]
    for key, maximum in NUMERIC.items():
        if key in body:
            value = body[key]
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= maximum:
                raise ValueError('Valeur invalide pour ' + key + '.')
            result[key] = round(float(value), 3)
    return kind, day, label.strip(), result


def body_plan(b):
    if not isinstance(b, dict) or b.get('mode') not in ('training','rest'):
        raise ValueError('Choisis Muscles ou Repos.')
    rest = b['mode'] == 'rest'
    selected = b.get('muscles', [])
    if not isinstance(selected, list) or len(selected)>12 or not all(isinstance(m,str) and m in MUSCLES for m in selected):
        raise ValueError('Groupes musculaires non reconnus.')
    selected = list(dict.fromkeys(selected)) if not rest else []
    if not selected and not rest:
        raise ValueError('Sélectionne au moins un muscle.')
    duration = 0 if rest else b.get('duration',0)
    effort = 0 if rest else b.get('effort',3)
    if (not isinstance(duration,int) or isinstance(duration,bool) or not 0 <= duration <= 300 or
        not isinstance(effort,int) or isinstance(effort,bool) or not (0 if rest else 1) <= effort <= 5):
        raise ValueError('Durée ou effort invalide.')
    note = b.get('note','')
    if not isinstance(note,str) or len(note)>500:
        raise ValueError('Note trop longue.')
    return b['mode'], selected, duration, effort, note


class Handler(BaseHTTPRequestHandler):
    server_version = 'ALSED/1.0'
    def log_message(self, fmt, *args):
        logging.info('%s %s', self.address_string(), fmt % args)

    def send(self, code, payload, headers=None):
        raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy',"default-src 'none'; frame-ancestors 'none'")
        for k,v in (headers or {}).items():self.send_header(k,v)
        self.send_header('Content-Length',str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def fail(self, code, message):
        self.send(code,{'error':message})

    def read_json(self):
        try: count=int(self.headers.get('Content-Length','0'))
        except ValueError: raise ValueError('Taille de requête invalide.')
        if count <= 0 or count > MAX_BODY:
            raise ValueError('Requête vide ou trop volumineuse.')
        raw=self.rfile.read(count)
        try:return json.loads(raw)
        except (json.JSONDecodeError,UnicodeDecodeError):raise ValueError('JSON invalide.')

    def csrf(self):
        # Same-origin JSON APIs. Requests from other origins must be blocked before writes.
        if self.headers.get('X-ALSED-Request') != '1':
            return False
        origin=self.headers.get('Origin')
        if origin:
            host=self.headers.get('Host','')
            return origin in ('https://'+host,'http://'+host)
        return True

    def secure(self):
        return (self.headers.get('X-Forwarded-Proto','').split(',')[0].strip()=='https' or
                self.headers.get('Forwarded','').startswith('proto=https') or
                os.getenv('ALSED_FORCE_SECURE_COOKIE','')=='1')

    def cookie(self,token=None):
        extra='; Secure' if self.secure() else ''
        if token:
            return f'{COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000'+extra
        return f'{COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0'+extra

    def current(self):
        cookie=SimpleCookie()
        try:cookie.load(self.headers.get('Cookie',''))
        except Exception:return None
        value=cookie.get(COOKIE)
        if not value:return None
        with conn() as db:
            row=db.execute('''SELECT u.id,u.email,u.role FROM sessions s JOIN users u ON u.id=s.user_id
                WHERE s.token_hash=? AND s.expires_at>?''',(token_hash(value.value),int(time.time()))).fetchone()
        return dict(row) if row else None

    def require(self):
        user=self.current()
        if not user:self.fail(401,'Connecte-toi pour continuer.')
        return user

    def do_GET(self):
        parts=urlsplit(self.path)
        path=unquote(parts.path)
        if path=='/api/health':return self.send(200,{'ok':True,'app':'ALSED. indépendant'})
        if path=='/api/bootstrap':
            with conn() as db:initialized=db.execute('SELECT EXISTS(SELECT 1 FROM users)').fetchone()[0]
            return self.send(200,{'initialized':bool(initialized)})
        if path.startswith('/api/'):
            user=self.require()
            if not user:return
            if path=='/api/me':return self.send(200,{'user':user})
            if path=='/api/data':
                with conn() as db:
                    entries=db.execute('SELECT * FROM entries WHERE user_id=? ORDER BY day DESC,created_at DESC LIMIT 3000',(user['id'],)).fetchall()
                    row=db.execute('SELECT payload FROM profiles WHERE user_id=?',(user['id'],)).fetchone()
                return self.send(200,{'entries':[scrub_entry(r) for r in entries],'profile':{**PROFILE,**(json.loads(row[0]) if row else {})}})
            if path=='/api/export':
                with conn() as db:
                    entries=db.execute('SELECT * FROM entries WHERE user_id=? ORDER BY day,created_at',(user['id'],)).fetchall()
                    profile=db.execute('SELECT payload FROM profiles WHERE user_id=?',(user['id'],)).fetchone()
                    muscles=db.execute('SELECT * FROM muscles WHERE user_id=? ORDER BY day',(user['id'],)).fetchall()
                return self.send(200,{
                    'format':'ALSED. independent export v1',
                    'exportedAt':utcnow(),
                    'profile':json.loads(profile[0]) if profile else PROFILE,
                    'entries':[scrub_entry(r) for r in entries],
                    'musclePlans':[{'day':r['day'],'mode':r['mode'],'muscles':json.loads(r['muscles']),'duration':r['duration'],'effort':r['effort'],'note':r['note']} for r in muscles],
                    'warning':'Photos are not embedded; back up the data/photos directory separately.'
                })
            if path=='/api/muscle-plans':
                try:yr=int(parse_qs(parts.query).get('year',[str(date.today().year)])[0]);assert 2020<=yr<=2100
                except (ValueError,AssertionError):return self.fail(400,'Année invalide.')
                with conn() as db:
                    rows=db.execute('SELECT * FROM muscles WHERE user_id=? AND day>=? AND day<? ORDER BY day',(user['id'],f'{yr}-01-01',f'{yr+1}-01-01')).fetchall()
                return self.send(200,{'records':[{'id':r['day'],'day':r['day'],'mode':r['mode'],'muscles':json.loads(r['muscles']),'duration':r['duration'],'effort':r['effort'],'note':r['note'],'updatedAt':r['updated_at']} for r in rows]})
            if path.startswith('/api/photos/'):
                id=path[len('/api/photos/'):]
                with conn() as db:row=db.execute('SELECT photo_name FROM entries WHERE id=? AND user_id=?',(id,user['id'])).fetchone()
                if not row or not row[0]:return self.fail(404,'Photo introuvable.')
                f=(DATA/'photos'/row[0]).resolve()
                if f.parent!=(DATA/'photos').resolve() or not f.exists():return self.fail(404,'Photo introuvable.')
                payload=f.read_bytes()
                mime='image/png' if f.suffix=='.png' else 'image/webp' if f.suffix=='.webp' else 'image/jpeg'
                self.send_response(200)
                self.send_header('Content-Type',mime)
                self.send_header('Cache-Control','private, no-store')
                self.send_header('X-Content-Type-Options','nosniff')
                self.send_header('Content-Length',str(len(payload)))
                self.end_headers();self.wfile.write(payload);return
            return self.fail(404,'Route inconnue.')
        if path=='/':path='/index.html'
        asset=(PUBLIC/path.lstrip('/')).resolve()
        if not asset.is_relative_to(PUBLIC.resolve()) or not asset.is_file():return self.fail(404,'Page introuvable.')
        blob=asset.read_bytes()
        mime=mimetypes.guess_type(str(asset))[0] or 'application/octet-stream'
        self.send_response(200)
        self.send_header('Content-Type',mime + ('; charset=utf-8' if mime in ('text/html','text/css','application/javascript') else ''))
        self.send_header('Content-Length',str(len(blob)))
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','strict-origin-when-cross-origin')
        if asset.name=='index.html':self.send_header('Cache-Control','no-store')
        else:self.send_header('Cache-Control','public,max-age=3600')
        self.end_headers();self.wfile.write(blob)

    def do_POST(self):self.mutate('POST')
    def do_PUT(self):self.mutate('PUT')
    def do_DELETE(self):self.mutate('DELETE')

    def mutate(self,method):
        if not self.csrf():return self.fail(403,'Requête refusée.')
        path=unquote(urlsplit(self.path).path)
        try:
            b=self.read_json() if method!='DELETE' else {}
            if method=='POST' and path=='/api/setup':
                token=os.getenv('ALSED_SETUP_TOKEN','')
                if not token or len(token)<20 or not isinstance(b.get('setupToken'),str) or not hmac.compare_digest(b['setupToken'],token):
                    return self.fail(403,'Clé de configuration invalide. Définis ALSED_SETUP_TOKEN sur le serveur.')
                with LOCK,conn() as db:
                    if db.execute('SELECT EXISTS(SELECT 1 FROM users)').fetchone()[0]:return self.fail(409,'Application déjà initialisée.')
                    email=self.email(b.get('email'))
                    password=self.password(b.get('password'))
                    uid=uuid.uuid4().hex
                    db.execute('INSERT INTO users VALUES (?,?,?,?,?)',(uid,email,hash_password(password),'owner',utcnow()))
                return self.send(201,{'ok':True,'message':'Compte propriétaire créé.'})
            if method=='POST' and path=='/api/login':
                email=self.email(b.get('email'))
                password=b.get('password','')
                with conn() as db:
                    row=db.execute('SELECT id,password_hash FROM users WHERE email=?',(email,)).fetchone()
                    ok=bool(row and isinstance(password,str) and check_password(password,row['password_hash']))
                    if not ok:
                        # Short delay reduces the usefulness of brute-force login probing.
                        time.sleep(.4);return self.fail(401,'Identifiants incorrects.')
                    token=secrets.token_urlsafe(36)
                    db.execute('INSERT INTO sessions VALUES (?,?,?)',(token_hash(token),row['id'],int(time.time())+30*86400))
                return self.send(200,{'ok':True},{'Set-Cookie':self.cookie(token)})
            if method=='POST' and path=='/api/logout':
                cookie=SimpleCookie()
                try:cookie.load(self.headers.get('Cookie',''))
                except Exception:pass
                if cookie.get(COOKIE):
                    with conn() as db:db.execute('DELETE FROM sessions WHERE token_hash=?',(token_hash(cookie[COOKIE].value),))
                return self.send(200,{'ok':True},{'Set-Cookie':self.cookie()})
            if method=='POST' and path=='/api/register':
                code=b.get('inviteCode','')
                if not isinstance(code,str) or len(code)<30:return self.fail(403,'Invitation invalide.')
                email=self.email(b.get('email'))
                password=self.password(b.get('password'))
                with LOCK,conn() as db:
                    row=db.execute('SELECT email,expires_at,used FROM invites WHERE code_hash=?',(token_hash(code),)).fetchone()
                    if not row or row['used'] or row['expires_at']<int(time.time()) or row['email'].casefold()!=email.casefold():
                        return self.fail(403,'Invitation invalide ou expirée.')
                    uid=uuid.uuid4().hex
                    db.execute('INSERT INTO users VALUES (?,?,?,?,?)',(uid,email,hash_password(password),'member',utcnow()))
                    db.execute('UPDATE invites SET used=1 WHERE code_hash=?',(token_hash(code),))
                return self.send(201,{'ok':True})
            user=self.require()
            if not user:return
            if method=='POST' and path=='/api/invites':
                if user['role']!='owner':return self.fail(403,'Réservé au propriétaire.')
                email=self.email(b.get('email'))
                code=secrets.token_urlsafe(32)
                with conn() as db:db.execute('INSERT INTO invites VALUES (?,?,?,0)',(token_hash(code),email,int(time.time())+7*86400))
                return self.send(201,{'inviteCode':code,'email':email,'expiresInDays':7})
            if method=='PUT' and path=='/api/profile':
                out={}
                for key,default in PROFILE.items():
                    value=b.get(key,default)
                    if not isinstance(value,(int,float)) or isinstance(value,bool) or not 0<=value<=10000:raise ValueError('Objectif invalide : '+key)
                    out[key]=float(value)
                with conn() as db:db.execute('INSERT INTO profiles VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET payload=excluded.payload',(user['id'],json.dumps(out)))
                return self.send(200,{'profile':out})
            if method=='POST' and path=='/api/entries':
                kind,day,label,payload=validate_entry(b)
                photo_name=None
                if b.get('photo'):
                    photo_name=self.save_photo(b['photo'],b.get('mimeType',''))
                id=uuid.uuid4().hex
                with conn() as db:db.execute('INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?)',(id,user['id'],day,kind,label,json.dumps(payload,ensure_ascii=False),photo_name,utcnow(),utcnow()))
                return self.send(201,{'id':id})
            if path.startswith('/api/entries/') and method in ('PUT','DELETE'):
                id=path.split('/')[-1]
                with conn() as db:
                    row=db.execute('SELECT * FROM entries WHERE id=? AND user_id=?',(id,user['id'])).fetchone()
                    if not row:return self.fail(404,'Entrée introuvable.')
                    if method=='DELETE':
                        db.execute('DELETE FROM entries WHERE id=? AND user_id=?',(id,user['id']))
                    else:
                        kind,day,label,payload=validate_entry(b,row)
                        db.execute('UPDATE entries SET day=?,label=?,payload=?,updated_at=? WHERE id=? AND user_id=?',(day,label,json.dumps(payload,ensure_ascii=False),utcnow(),id,user['id']))
                if method=='DELETE' and row['photo_name']:
                    try:(DATA/'photos'/row['photo_name']).unlink(missing_ok=True)
                    except OSError:pass
                return self.send(200,{'ok':True})
            if path.startswith('/api/muscle-plans/') and method in ('PUT','DELETE'):
                day=path.rsplit('/',1)[1]
                if not date_valid(day):return self.fail(400,'Date invalide.')
                if method=='DELETE':
                    with conn() as db:db.execute('DELETE FROM muscles WHERE user_id=? AND day=?',(user['id'],day))
                    return self.send(200,{'ok':True})
                mode,muscles,duration,effort,note=body_plan(b)
                stamp=utcnow()
                with conn() as db:
                    db.execute('''INSERT INTO muscles VALUES (?,?,?,?,?,?,?,?)
                    ON CONFLICT(user_id,day) DO UPDATE SET mode=excluded.mode,muscles=excluded.muscles,duration=excluded.duration,
                    effort=excluded.effort,note=excluded.note,updated_at=excluded.updated_at''',
                    (user['id'],day,mode,json.dumps(muscles,ensure_ascii=False),duration,effort,note,stamp))
                return self.send(200,{'record':{'id':day,'day':day,'mode':mode,'muscles':muscles,'duration':duration,'effort':effort,'note':note,'updatedAt':stamp}})
            if method=='POST' and path=='/api/import':
                return self.import_records(user,b)
            return self.fail(404,'Route inconnue.')
        except sqlite3.IntegrityError:
            self.fail(409,'Adresse ou enregistrement déjà utilisé.')
        except ValueError as exc:
            self.fail(400,str(exc))
        except Exception:
            logging.exception('Unexpected API error')
            self.fail(500,'Erreur serveur. Consulte les journaux côté hébergement.')

    @staticmethod
    def email(v):
        if not isinstance(v,str) or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',v) or len(v)>254:raise ValueError('Adresse e-mail invalide.')
        return v.strip().lower()

    @staticmethod
    def password(p):
        if not isinstance(p,str) or len(p)<12 or len(p)>128:raise ValueError('Choisis un mot de passe de 12 caractères minimum.')
        return p

    @staticmethod
    def save_photo(base64str,mime):
        if mime not in ('image/jpeg','image/png','image/webp') or not isinstance(base64str,str) or len(base64str)>5500000:raise ValueError('Photo invalide.')
        try:photo=base64.b64decode(base64str,validate=True)
        except ValueError:raise ValueError('Photo invalide.')
        if not (0<len(photo)<=4_000_000):raise ValueError('Photo trop lourde.')
        if mime=='image/png' and not photo.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError('Photo PNG invalide.')
        if mime=='image/jpeg' and not photo.startswith(b'\xff\xd8\xff'):raise ValueError('Photo JPEG invalide.')
        if mime=='image/webp' and not (photo.startswith(b'RIFF') and photo[8:12]==b'WEBP'):raise ValueError('Photo WebP invalide.')
        suffix={'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp'}[mime]
        filename=uuid.uuid4().hex+suffix
        (DATA/'photos'/filename).write_bytes(photo)
        return filename

    def import_records(self,user,b):
        if not isinstance(b,dict) or 'entries' not in b or not isinstance(b['entries'],list) or len(b['entries'])>6000:
            raise ValueError('Le fichier doit contenir une liste entries (max. 6000).')
        added=0;skipped=0
        imported_plans=0
        with conn() as db:
            for i,raw in enumerate(b['entries']):
                if not isinstance(raw,dict):skipped+=1;continue
                if raw.get('kind') not in KINDS or not date_valid(raw.get('day')):skipped+=1;continue
                label=raw.get('label','Entrée importée')
                fields={key:raw[key] for key in ('note','quality',*NUMERIC) if key in raw}
                try:kind,day,label,payload=validate_entry({'kind':raw['kind'],'day':raw['day'],'label':label,**fields})
                except ValueError:skipped+=1;continue
                old_id=str(raw.get('id',i))[:120]
                # Stable identity on repeated imports, bound to user account. No foreign user ids retained.
                id=hashlib.sha256((user['id']+':'+old_id+':'+day+':'+kind).encode()).hexdigest()
                ts=str(raw.get('createdAt',utcnow()))[:80]
                cur=db.execute('INSERT OR IGNORE INTO entries VALUES (?,?,?,?,?,?,?,?,?)',
                    (id,user['id'],day,kind,label,json.dumps(payload,ensure_ascii=False),None,ts,ts))
                added+=int(cur.rowcount>0);skipped+=int(cur.rowcount==0)
            if isinstance(b.get('profile'),dict):
                source=b['profile']
                data={k:float(source[k]) if isinstance(source.get(k),(float,int)) and not isinstance(source[k],bool) and 0<=source[k]<=10000 else v for k,v in PROFILE.items()}
                db.execute('INSERT INTO profiles VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET payload=excluded.payload',(user['id'],json.dumps(data)))
            plans=b.get('musclePlans',[])
            if isinstance(plans,list):
                for plan in plans[:3000]:
                    if not isinstance(plan,dict) or not date_valid(plan.get('day')):continue
                    try:mode,selected,duration,effort,note=body_plan(plan)
                    except ValueError:continue
                    cursor=db.execute('INSERT OR IGNORE INTO muscles VALUES (?,?,?,?,?,?,?,?)',
                        (user['id'],plan['day'],mode,json.dumps(selected,ensure_ascii=False),duration,effort,note,utcnow()))
                    imported_plans+=int(cursor.rowcount>0)
        return self.send(200,{'added':added,'skipped':skipped,'importedPlans':imported_plans,'note':'Les photos hébergées par AppDeploy ne sont pas incluses dans cet import JSON.'})


def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    init_db()
    server=ThreadingHTTPServer(('0.0.0.0',PORT),Handler)
    logging.info('ALSED. independent running on port %s',PORT)
    server.serve_forever()


if __name__=='__main__':main()
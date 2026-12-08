import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import storage


router = APIRouter(prefix='/api/auth')
ACCOUNT_TTL = 7 * 24 * 60 * 60
GUEST_TTL = 60 * 60
GUEST_PREFIX = 'guest_'
LOOPBACK_HOSTS = ('localhost', '127.0.0.1', '::1')
USERNAME = re.compile(r'[a-zA-Z0-9_]{3,32}')
password_workers = threading.BoundedSemaphore(4)
rate_lock = threading.Lock()
attempts: dict[tuple[str, str], tuple[int, float]] = {}


@dataclass(frozen=True)
class Workspace:
    owner: str | None = None
    username: str | None = None

    @property
    def guest(self):
        return self.owner != storage.LOCAL and self.username is None


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


def public_origin():
    return os.environ.get('DRIFTSENTINEL_PUBLIC_ORIGIN', '').strip().rstrip('/')


def joblib_available(request: Request):
    origin = urlsplit(public_origin())
    if not origin.scheme:
        return True
    return (
        os.environ.get('DRIFTSENTINEL_LOCAL_ACCOUNT_MODELS') == '1'
        and origin.scheme == 'http'
        and origin.hostname in LOOPBACK_HOSTS
        and request.url.hostname in LOOPBACK_HOSTS
        and request.client is not None
        and request.client.host in LOOPBACK_HOSTS
    )


def init_accounts():
    origin = urlsplit(public_origin())
    loopback = origin.hostname in LOOPBACK_HOSTS
    if (not origin.hostname or origin.username is not None or origin.path or origin.query or origin.fragment
            or not (origin.scheme == 'https' or (origin.scheme == 'http' and loopback))):
        raise RuntimeError('DRIFTSENTINEL_PUBLIC_ORIGIN requires an HTTPS origin or a loopback HTTP origin.')
    with storage.connection() as db:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS accounts (
                id TEXT PRIMARY KEY, username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                salt BLOB NOT NULL, password_hash BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY, owner TEXT NOT NULL, expires_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS sessions_expiration ON sessions (expires_at);
        ''')
    prune_sessions()


def prune_sessions():
    with storage.connection() as db:
        now = int(time.time())
        db.execute('''DELETE FROM experiments WHERE owner IN (
            SELECT owner FROM sessions WHERE expires_at <= ? AND substr(owner, 1, 6) = 'guest_'
        ) AND json_extract(document, '$.status') NOT IN ('queued', 'running')''', (now,))
        db.execute('''DELETE FROM sessions WHERE expires_at <= ? AND (
            substr(owner, 1, 6) != 'guest_' OR owner NOT IN (SELECT owner FROM experiments)
        )''', (now,))


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def cookie_name(kind):
    prefix = '__Host-' if public_origin().startswith('https://') else ''
    return f'{prefix}ds_{kind}'


def workspace(request: Request):
    if not public_origin():
        return Workspace(storage.LOCAL)
    account = request.cookies.get(cookie_name('account'))
    guest = request.cookies.get(cookie_name('guest'))
    if account or guest:
        with storage.connection() as db:
            row = db.execute('''SELECT sessions.owner, accounts.username FROM sessions
                LEFT JOIN accounts ON accounts.id = sessions.owner
                WHERE expires_at > ? AND ((token_hash = ? AND accounts.id IS NOT NULL)
                   OR (token_hash = ? AND accounts.id IS NULL))
                ORDER BY accounts.id IS NULL LIMIT 1''', (int(time.time()), digest(account or ''), digest(guest or ''))).fetchone()
            if row:
                return Workspace(row['owner'], row['username'])
    return Workspace()


def personal_workspace(current: Workspace = Depends(workspace)):
    if current.guest:
        raise HTTPException(401, '请登录后使用个人工作区')
    return current


def local_workspace():
    if public_origin():
        raise HTTPException(403, '请在本地工作区接入 Python 适配器；在线工作区可上传 ONNX。')
    return Workspace(storage.LOCAL)


def model_workspace(request: Request, current: Workspace = Depends(personal_workspace)):
    if not joblib_available(request):
        raise HTTPException(403, '当前站点支持上传 ONNX，.joblib 适用于启用此功能的本机工作区。')
    return current


def rate_limit(request, action, maximum):
    ip = request.client.host if request.client else ''
    key = (ip, action)
    now = time.monotonic()
    with rate_lock:
        if len(attempts) >= 4096:
            expired = [key for key, (_, end) in attempts.items() if end <= now]
            for entry in expired:
                del attempts[entry]
            if len(attempts) >= 4096 and key not in attempts:
                raise HTTPException(429, '服务繁忙，请稍后重试')
        count, deadline = attempts.get(key, (0, now + 60))
        if deadline <= now:
            count, deadline = 0, now + 60
        if count >= maximum:
            raise HTTPException(429, '请求过于频繁，请稍后重试')
        attempts[key] = (count + 1, deadline)


def password_hash(password, salt):
    if not password_workers.acquire(blocking=False):
        raise HTTPException(429, '登录服务繁忙，请稍后重试')
    try:
        return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2)
    finally:
        password_workers.release()


def start_session(response, owner, kind, ttl, previous=None):
    token = secrets.token_urlsafe(32)
    with storage.connection() as db:
        db.execute('INSERT INTO sessions VALUES (?, ?, ?)', (digest(token), owner, int(time.time()) + ttl))
        if previous:
            db.execute('DELETE FROM sessions WHERE token_hash=? AND owner IN (SELECT id FROM accounts)',
                       (digest(previous),))
    response.set_cookie(cookie_name(kind), token, max_age=ttl, httponly=True, samesite='lax',
                        secure=public_origin().startswith('https://'))


def guest_workspace(request, response):
    rate_limit(request, 'guest', 8)
    prune_sessions()
    owner = GUEST_PREFIX + secrets.token_hex(16)
    start_session(response, owner, 'guest', GUEST_TTL)
    return Workspace(owner)


def begin_account_session(request, response, owner, username):
    prune_sessions()
    start_session(response, owner, 'account', ACCOUNT_TTL, request.cookies.get(cookie_name('account')))
    response.delete_cookie(cookie_name('guest'), httponly=True, secure=public_origin().startswith('https://'))
    return {'mode': 'online', 'account': {'id': owner, 'username': username}}


def require_online():
    if not public_origin():
        raise HTTPException(404, '当前使用本地工作区')


@router.get('/session')
def session(current: Workspace = Depends(workspace)):
    account = {'id': current.owner, 'username': current.username} if current.username else None
    return {'mode': 'online' if public_origin() else 'local', 'account': account}


@router.post('/register', status_code=201, dependencies=[Depends(require_online)])
def register(payload: Credentials, request: Request, response: Response):
    rate_limit(request, 'register', 6)
    username = payload.username.strip()
    if not USERNAME.fullmatch(username) or len(payload.password) < 10:
        raise HTTPException(422, '用户名须为 3–32 位字母、数字或下划线，密码至少 10 个字符')
    owner = 'user_' + secrets.token_hex(16)
    salt = secrets.token_bytes(16)
    hashed = password_hash(payload.password, salt)
    with storage.connection() as db:
        try:
            db.execute('INSERT INTO accounts VALUES (?, ?, ?, ?)', (owner, username, salt, hashed))
        except sqlite3.IntegrityError as error:
            raise HTTPException(409, '该用户名已被使用') from error
    return begin_account_session(request, response, owner, username)


@router.post('/login', dependencies=[Depends(require_online)])
def login(payload: Credentials, request: Request, response: Response):
    rate_limit(request, 'login', 10)
    with storage.connection() as db:
        account = db.execute('SELECT * FROM accounts WHERE username=?', (payload.username.strip(),)).fetchone()
    hashed = password_hash(payload.password, account['salt'] if account else bytes(16))
    if not account or not hmac.compare_digest(hashed, account['password_hash']):
        raise HTTPException(401, '用户名或密码不正确')
    return begin_account_session(request, response, account['id'], account['username'])


@router.post('/logout', dependencies=[Depends(require_online)])
def logout(request: Request, response: Response):
    name = cookie_name('account')
    token = request.cookies.get(name)
    if token:
        with storage.connection() as db:
            db.execute('DELETE FROM sessions WHERE token_hash=? AND owner IN (SELECT id FROM accounts)', (digest(token),))
    response.delete_cookie(name, httponly=True, secure=public_origin().startswith('https://'))
    return {'ok': True}

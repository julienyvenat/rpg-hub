from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import ceil
import hashlib
import hmac
import secrets
from threading import BoundedSemaphore
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import event, text, func
from sqlalchemy.engine import make_url
from sqlmodel import Field, Session, SQLModel, create_engine, delete, select

from .observability import bind

PASSWORD_WORKERS = BoundedSemaphore(2)


def now():
    return datetime.now(timezone.utc)


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def csrf(cookie):
    return hmac.new(cookie.encode(),b"rpg-hub-csrf-v1",hashlib.sha256).hexdigest()


class AccountError(ValueError):
    def __init__(self,code,status=400,*,retry_after=None,detail=None):
        self.code,self.status,self.retry_after,self.detail=code,status,retry_after,detail
        super().__init__(code)


class User(SQLModel,table=True):
    id: str = Field(default_factory=lambda:"user/"+str(uuid4()),primary_key=True)
    username: str = Field(unique=True,index=True)
    password_hash: str
    active: bool = True
    global_role: str = "user"
    created_at: datetime = Field(default_factory=now)


class BrowserSession(SQLModel,table=True):
    token_hash: str = Field(primary_key=True)
    user_id: str = Field(foreign_key="user.id",index=True)
    csrf_hash: str
    expires_at: datetime
    revoked: bool = False


class AccountInvitation(SQLModel,table=True):
    token_hash: str = Field(primary_key=True)
    creator_id: str = Field(foreign_key="user.id")
    expires_at: datetime
    used_at: datetime | None = None


class PasswordReset(SQLModel,table=True):
    token_hash: str = Field(primary_key=True)
    user_id: str = Field(foreign_key="user.id",index=True)
    expires_at: datetime
    used_at: datetime | None = None


class Attempt(SQLModel,table=True):
    id: str = Field(default_factory=lambda:str(uuid4()),primary_key=True)
    key_hash: str = Field(index=True)
    created_at: datetime = Field(default_factory=now,index=True)


def database_engine(database_url):
    url=make_url(database_url)
    if url.drivername not in ('sqlite','postgresql+psycopg') or url.drivername=='sqlite' and not url.database:
        raise ValueError('Use file SQLite or PostgreSQL with psycopg')
    engine=create_engine(database_url,connect_args={"check_same_thread":False,"timeout":30} if url.drivername=='sqlite' else {},
                         pool_pre_ping=True)
    if engine.dialect.name=='sqlite':
        @event.listens_for(engine,"connect")
        def configure(dbapi,_):
            dbapi.execute("PRAGMA foreign_keys=ON")
            dbapi.execute("PRAGMA busy_timeout=30000")
    return engine


class Accounts:
    def __init__(self, database_url, *, registration=False, invitations=True):
        self.engine=database_engine(database_url)
        from rpg_hub.migrations import upgrade_database
        try:
            upgrade_database(self.engine)
        except Exception:
            self.engine.dispose()
            raise
        self.registration=registration
        self.invitations=invitations
        self.hasher=PasswordHasher(time_cost=3,memory_cost=65536,parallelism=4)
        self.dummy_hash=self.hash_password(secrets.token_urlsafe(32))

    def hash_password(self,password):
        with PASSWORD_WORKERS:
            return self.hasher.hash(password)

    def verify_password(self,hashed,password):
        with PASSWORD_WORKERS:
            return self.hasher.verify(hashed,password)

    def close(self):
        self.engine.dispose()

    def transaction(self,session):
        if self.engine.dialect.name=='sqlite':
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        else:
            from rpg_hub.migrations import WRITE_LOCK
            # Preserve the existing v1 serialized-write semantics across all replicas.
            session.execute(text('SELECT pg_advisory_xact_lock(:key)'),{'key':WRITE_LOCK})

    def throttle(self, action, username, ip, *, check=True, record=True):
        """Per-user and per-IP budget; check=False/record=False split it for failure-only counting."""
        cutoff=now()-timedelta(minutes=15)
        with Session(self.engine) as session:
            self.transaction(session)
            session.exec(delete(Attempt).where(Attempt.created_at<cutoff))
            keys=[(digest(action+":user:"+username),10),(digest(action+":ip:"+ip),30)]
            if check:
                for key,limit in keys:
                    attempts=session.exec(select(Attempt).where(Attempt.key_hash==key,Attempt.created_at>=cutoff)).all()
                    if len(attempts)>=limit:
                        raise AccountError("rate_limited",429)
            if record:
                for key,_ in keys:
                    session.add(Attempt(key_hash=key))
            session.commit()

    def service_token_budget(self, session, service, ip, *, authenticated):
        """Caller holds the write transaction; false credentials never lock valid ones.

        At most 128*7 service successes per window across the known platform
        services; the distinct IP ceiling also bounds a shared egress address.
        Only hashes, never credentials or JWTs, are stored in Attempt.
        """
        moment=now()
        cutoff=moment-timedelta(seconds=900)
        stale=session.exec(select(Attempt.id).where(Attempt.created_at<cutoff)
                           .order_by(Attempt.created_at,Attempt.id).limit(256)).all()
        if stale:
            session.exec(delete(Attempt).where(Attempt.id.in_(stale)))
        if authenticated:
            keys=[(digest('service-token:success:service:'+service),128),
                  (digest('service-token:success:ip:'+ip),512)]
        else:
            keys=[(digest('service-token:failure:pair:'+service+':'+ip),10),
                  (digest('service-token:failure:ip:'+ip),30)]
        retry=0
        for key,limit in keys:
            count,oldest=session.exec(select(func.count(Attempt.id),func.min(Attempt.created_at))
                .where(Attempt.key_hash==key,Attempt.created_at>cutoff)).one()
            if count>=limit:
                retry=max(retry,max(1,ceil((utc(oldest)+timedelta(seconds=900)-moment).total_seconds())))
        if retry:
            # Persist bounded housekeeping, even for a denied request. No attempt
            # is added on denial, so sustained traffic cannot extend the window.
            session.commit()
            raise AccountError('rate_limited',429,retry_after=retry)
        for key,_ in keys:
            session.add(Attempt(key_hash=key,created_at=moment))

    def bootstrap(self,username,password):
        hashed=self.hash_password(password)
        with Session(self.engine) as session:
            self.transaction(session)
            if session.exec(select(User).where(User.global_role=="admin")).first():
                raise AccountError("admin_already_exists",409)
            if session.exec(select(User).where(User.username==username)).first():
                raise AccountError("username_unavailable",409)
            user=User(username=username,password_hash=hashed,global_role="admin")
            session.add(user)
            session.commit()
            session.refresh(user)
            return user

    def create_user(self,username,password):
        """Operator-created non-admin account (CLI); never grants the admin role."""
        hashed=self.hash_password(password)
        with Session(self.engine) as session:
            self.transaction(session)
            if session.exec(select(User).where(User.username==username)).first():
                raise AccountError("username_unavailable",409)
            user=User(username=username,password_hash=hashed,global_role="user")
            session.add(user)
            session.commit()
            session.refresh(user)
            return user

    def require_admin(self,session,ident,cookie=None):
        if cookie is not None:
            browser=session.get(BrowserSession,digest(cookie))
            if browser is None or browser.user_id!=ident or browser.revoked or utc(browser.expires_at)<=now():
                raise AccountError("unauthorized",401)
        user=session.get(User,ident)
        if user is None or not user.active or user.global_role!="admin":
            raise AccountError("forbidden",403)
        return user

    def invite(self,admin,*,cookie=None):
        if not self.invitations:
            raise AccountError("invitations_disabled",403)
        token=secrets.token_urlsafe(32)
        with Session(self.engine) as session:
            self.transaction(session)
            self.require_admin(session,admin,cookie)
            session.add(AccountInvitation(token_hash=digest(token),creator_id=admin,expires_at=now()+timedelta(days=2)))
            session.commit()
        return token

    def register(self,username,password,invitation=None):
        if not self.invitations:
            raise AccountError("invitation_invalid",403)
        hashed=self.hash_password(password)
        with Session(self.engine) as session:
            self.transaction(session)
            record=session.get(AccountInvitation,digest(invitation)) if invitation else None
            if not self.registration and (record is None or record.used_at is not None or utc(record.expires_at)<=now()):
                raise AccountError("invitation_invalid",403)
            if invitation and (record is None or record.used_at is not None or utc(record.expires_at)<=now()):
                raise AccountError("invitation_invalid",403)
            if session.exec(select(User).where(User.username==username)).first():
                raise AccountError("username_unavailable",409)
            user=User(username=username,password_hash=hashed)
            if record:
                record.used_at=now()
                session.add(record)
            session.add(user)
            session.commit()
            session.refresh(user)
            return user

    def login(self,username,password,ip):
        self.throttle("login",username,ip)
        with Session(self.engine) as session:
            user=session.exec(select(User).where(User.username==username)).first()
            original=user.password_hash if user else self.dummy_hash
            try:
                valid=self.verify_password(original,password)
            except VerificationError:
                valid=False
        if not valid or user is None or not user.active:
            raise AccountError("invalid_credentials",401)
        cookie=secrets.token_urlsafe(32)
        with Session(self.engine) as session:
            self.transaction(session)
            current=session.get(User,user.id)
            # Recheck active account and password under the same lock as session creation.
            if not current.active or current.password_hash!=original:
                raise AccountError("invalid_credentials",401)
            if self.hasher.check_needs_rehash(original):
                current.password_hash=self.hash_password(password)
                session.add(current)
            session.add(BrowserSession(token_hash=digest(cookie),user_id=user.id,csrf_hash=digest(csrf(cookie)),expires_at=now()+timedelta(hours=8)))
            session.commit()
        return user,cookie

    def authenticate(self,cookie):
        if not cookie or len(cookie)>128:
            raise AccountError("unauthorized",401)
        with Session(self.engine) as session:
            record=session.get(BrowserSession,digest(cookie))
            if record is None or record.revoked or utc(record.expires_at)<=now():
                raise AccountError("unauthorized",401)
            user=session.get(User,record.user_id)
            if user is None or not user.active:
                raise AccountError("unauthorized",401)
            bind(user_id=user.id)
            return user,record

    def mutation(self,cookie,csrf_token):
        user,record=self.authenticate(cookie)
        if not csrf_token or not hmac.compare_digest(record.csrf_hash,digest(csrf_token)):
            raise AccountError("csrf_invalid",403)
        return user

    def logout(self,cookie,global_logout=False):
        user,_=self.authenticate(cookie)
        with Session(self.engine) as session:
            self.transaction(session)
            records=session.exec(select(BrowserSession).where(BrowserSession.user_id==user.id)).all() if global_logout else [session.get(BrowserSession,digest(cookie))]
            for record in records:
                record.revoked=True
                session.add(record)
            session.commit()

    def reset_token(self,admin,user_id,*,cookie=None):
        token=secrets.token_urlsafe(32)
        with Session(self.engine) as session:
            self.transaction(session)
            self.require_admin(session,admin,cookie)
            if session.get(User,user_id) is None:
                raise AccountError("not_found",404)
            # A newer reset invalidates all previous unused reset links.
            for old in session.exec(select(PasswordReset).where(PasswordReset.user_id==user_id,PasswordReset.used_at==None)).all():
                old.used_at=now()
                session.add(old)
            session.add(PasswordReset(token_hash=digest(token),user_id=user_id,expires_at=now()+timedelta(minutes=30)))
            session.commit()
        return token

    def reset(self,token,password,ip):
        self.throttle("reset",digest(token),ip)
        hashed=self.hash_password(password)
        with Session(self.engine) as session:
            self.transaction(session)
            record=session.get(PasswordReset,digest(token))
            if record is None or record.used_at is not None or utc(record.expires_at)<=now():
                raise AccountError("reset_invalid",403)
            user=session.get(User,record.user_id)
            if user is None or not user.active:
                raise AccountError("reset_invalid",403)
            record.used_at=now()
            user.password_hash=hashed
            session.add(record)
            session.add(user)
            for browser in session.exec(select(BrowserSession).where(BrowserSession.user_id==user.id)).all():
                browser.revoked=True
                session.add(browser)
            session.commit()

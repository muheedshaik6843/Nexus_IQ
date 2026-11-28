from datetime import datetime, timedelta, timezone
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.orm import Session
from .config import settings
from .db import get_db
from .models import User, Membership

passwords = PasswordHash.recommended()
oauth = OAuth2PasswordBearer(tokenUrl="/v1/auth/login")
def hash_password(value: str) -> str: return passwords.hash(value)
def verify_password(value: str, hashed: str) -> bool: return passwords.verify(value, hashed)
def mint(user_id: str) -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_minutes)
    return jwt.encode({"sub": user_id, "exp": exp, "iss": "nexusiq"}, settings.jwt_secret, algorithm="HS256")
def principal(token: str = Depends(oauth), db: Session = Depends(get_db)):
    try:
        uid = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"], issuer="nexusiq")["sub"]
    except jwt.PyJWTError as exc:
        raise HTTPException(401, "Invalid or expired token") from exc
    user = db.get(User, uid)
    if not user: raise HTTPException(401, "Unknown user")
    membership = db.scalar(select(Membership).where(Membership.user_id == user.id).order_by(Membership.created_at))
    if not membership: raise HTTPException(403, "No workspace membership")
    return {"user": user, "org_id": membership.org_id, "role": membership.role}
def require_role(*roles):
    def check(p=Depends(principal)):
        if p["role"] not in roles: raise HTTPException(403, "Insufficient role")
        return p
    return check

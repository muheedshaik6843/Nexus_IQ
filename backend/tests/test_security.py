from app.security import hash_password, verify_password, mint
import jwt
from app.config import settings

def test_password_hash_roundtrip():
    hashed=hash_password("correct horse battery staple")
    assert hashed != "correct horse battery staple"
    assert verify_password("correct horse battery staple",hashed)
    assert not verify_password("wrong",hashed)

def test_access_token_has_issuer_and_subject():
    claims=jwt.decode(mint("user-123"),settings.jwt_secret,algorithms=["HS256"],issuer="nexusiq")
    assert claims["sub"]=="user-123"

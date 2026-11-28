import argparse, secrets
from .db import Base, engine, SessionLocal
from .models import Organization, User, Membership
from .security import hash_password

def bootstrap_owner(email: str, name: str):
    Base.metadata.create_all(engine)
    password=secrets.token_urlsafe(18)
    with SessionLocal() as db:
        user=User(email=email.lower(),password_hash=hash_password(password)); org=Organization(name=name)
        db.add_all([user,org]); db.flush(); db.add(Membership(org_id=org.id,user_id=user.id,role="owner")); db.commit()
        print(f"workspace_id={org.id}\nemail={email.lower()}\none_time_password={password}")
if __name__=="__main__":
    parser=argparse.ArgumentParser(); sub=parser.add_subparsers(dest="cmd",required=True); b=sub.add_parser("bootstrap-owner")
    b.add_argument("--email",required=True); b.add_argument("--org",required=True); args=parser.parse_args()
    if args.cmd=="bootstrap-owner": bootstrap_owner(args.email,args.org)

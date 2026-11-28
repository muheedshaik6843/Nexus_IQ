import boto3
from botocore.client import Config
from pathlib import Path
from .config import settings

def client():
    return boto3.client("s3", endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key, aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region, config=Config(signature_version="s3v4"))
def ensure_bucket():
    if settings.local_services:
        (Path(settings.local_data_dir) / "objects").mkdir(parents=True, exist_ok=True)
        return
    s3 = client()
    try: s3.head_bucket(Bucket=settings.s3_bucket)
    except Exception: s3.create_bucket(Bucket=settings.s3_bucket)
def put(key: str, data: bytes, mime: str):
    if settings.local_services:
        base=(Path(settings.local_data_dir) / "objects").resolve()
        target=(base / key).resolve()
        if base not in target.parents: raise ValueError("invalid object key")
        target.parent.mkdir(parents=True,exist_ok=True); target.write_bytes(data)
        return
    args={"Bucket":settings.s3_bucket,"Key":key,"Body":data,"ContentType":mime}
    if not settings.s3_endpoint_url: args["ServerSideEncryption"]="AES256"
    client().put_object(**args)
def get(key: str) -> bytes:
    if settings.local_services: return (Path(settings.local_data_dir)/"objects"/key).read_bytes()
    return client().get_object(Bucket=settings.s3_bucket, Key=key)["Body"].read()
def delete(key: str):
    if settings.local_services: (Path(settings.local_data_dir)/"objects"/key).unlink(missing_ok=True)
    else: client().delete_object(Bucket=settings.s3_bucket, Key=key)

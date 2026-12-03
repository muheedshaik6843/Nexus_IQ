import hashlib, logging, re, uuid
from threading import Lock
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from .config import settings
from .db import get_db, SessionLocal
from .models import User, Membership, Organization, Document, Conversation, Message, Approval, AuditEvent
from .security import principal, verify_password, hash_password, mint, require_role
from .storage import ensure_bucket, put, get, client
from .ingestion import extract, index_document, has_active_document_index, qdrant
from .rag import answer
from .agent import build_graph, begin, decide
from langgraph.checkpoint.memory import MemorySaver

logging.basicConfig(level=settings.log_level)
log = logging.getLogger(__name__)

def _check_external_services() -> dict:
    """Report which external services are reachable at startup."""
    checks = {}
    # Qdrant
    try:
        qdrant().collection_exists(settings.qdrant_collection)
        checks["qdrant"] = "reachable"
    except Exception as exc:
        checks["qdrant"] = f"unreachable: {type(exc).__name__}"
    # S3
    if settings.local_services:
        checks["s3"] = "local (file system)"
    else:
        try:
            client().head_bucket(Bucket=settings.s3_bucket)
            checks["s3"] = "reachable"
        except Exception as exc:
            checks["s3"] = f"unreachable: {type(exc).__name__}"
    # LLM provider
    if settings.llm_mode == "mock":
        checks["llm"] = "mock (no key needed)"
    elif settings.llm_mode == "nvidia":
        checks["llm"] = "configured" if settings.nvidia_api_key else "missing NVIDIA_API_KEY"
    elif settings.llm_mode == "gemini":
        checks["llm"] = "configured" if settings.gemini_api_key else "missing GEMINI_API_KEY"
    else:
        checks["llm"] = "configured" if settings.hf_token else "missing HF_TOKEN"
    return checks

@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_bucket()
    svc = _check_external_services()
    log.info("External services: %s", svc)
    # A Render restart can interrupt an in-process background task. Make that
    # visible and allow the user to retry instead of leaving a document stuck.
    from sqlalchemy import update
    with SessionLocal() as db:
        db.execute(update(Document).where(Document.status == "processing").values(
            status="failed", error_code="worker_restarted"))
        # A reindex starts only from ready, so the old Qdrant generation remains
        # usable if Render restarted before the replacement finished.
        db.execute(update(Document).where(Document.status == "reindexing").values(
            status="ready", error_code="worker_restarted"))
        db.commit()
    yield
    from .ingestion import _qdrant_client
    if _qdrant_client is not None and settings.local_services: _qdrant_client.close()

app=FastAPI(title="NexusIQ API",version="0.1.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=settings.frontend_origins.split(","),allow_credentials=True,allow_methods=["GET","POST","DELETE"],allow_headers=["Authorization","Content-Type"])
graph=build_graph(MemorySaver()) # Replace with PostgresSaver in deployed multi-worker environment.
_INGESTION_LOCK = Lock()

class LoginIn(BaseModel): email:str; password:str
class SignupIn(BaseModel):
    email:str=Field(min_length=5,max_length=320)
    password:str=Field(min_length=12,max_length=128)
    workspace_name:str=Field(min_length=2,max_length=120)
class ChatIn(BaseModel): conversation_id:str|None=None; question:str=Field(min_length=2,max_length=4000); document_ids:list[str]=Field(default_factory=list,max_length=20)
class ApprovalIn(BaseModel): approved:bool; note:str=""

@app.get("/healthz")
def health():
    return {"ok": True, "env": settings.app_env, "services": _check_external_services()}

@app.get("/")
def root():
    return {
        "name": "NexusIQ API",
        "version": "0.1.0",
        "status": "running",
        "docs": "/docs",
        "health": "/healthz",
        "endpoints": {
            "auth": ["/v1/auth/login", "/v1/auth/signup"],
            "documents": ["/v1/documents"],
            "chat": ["/v1/chat"],
            "status": ["/v1/status"]
        }
    }

@app.get("/v1/status")
def status(p=Depends(principal)):
    ready = (bool(settings.nvidia_api_key) if settings.llm_mode == "nvidia" else
             bool(settings.gemini_api_key) if settings.llm_mode == "gemini" else
             bool(settings.hf_token) if settings.llm_mode == "provider" else True)
    model = settings.nvidia_model if settings.llm_mode == "nvidia" else settings.gemini_model if settings.llm_mode == "gemini" else settings.hf_chat_model if settings.llm_mode == "provider" else "mock"
    return {"llm_mode":settings.llm_mode,"model":model,"provider_ready":ready}

@app.post("/v1/auth/login")
def login(body:LoginIn,db:Session=Depends(get_db)):
    user=db.scalar(select(User).where(User.email==body.email.lower()))
    if not user or not verify_password(body.password,user.password_hash): raise HTTPException(401,"Invalid credentials")
    return {"access_token":mint(user.id),"token_type":"bearer","expires_in":settings.access_token_minutes*60}

@app.post("/v1/auth/signup",status_code=201)
def signup(body:SignupIn,db:Session=Depends(get_db)):
    email=body.email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",email): raise HTTPException(422,"Enter a valid email address")
    if db.scalar(select(User).where(User.email==email)): raise HTTPException(409,"An account with this email already exists")
    workspace_name=body.workspace_name.strip()
    if len(workspace_name)<2: raise HTTPException(422,"Workspace name must contain at least 2 characters")
    user=User(email=email,password_hash=hash_password(body.password))
    org=Organization(name=workspace_name)
    db.add_all([user,org]); db.flush()
    db.add(Membership(org_id=org.id,user_id=user.id,role="owner"))
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        if db.scalar(select(User).where(User.email==email)):
            raise HTTPException(409,"An account with this email already exists") from exc
        raise
    return {"access_token":mint(user.id),"token_type":"bearer","expires_in":settings.access_token_minutes*60}

@app.get("/v1/me")
def me(p=Depends(principal),db:Session=Depends(get_db)):
    org=db.get(Organization,p["org_id"])
    return {"id":p["user"].id,"email":p["user"].email,"organization_id":p["org_id"],"organization_name":org.name if org else "Workspace","role":p["role"]}

def _ingest_document(document_id: str, event_type: str = "document.ingested"):
    # The free Render instance has 512 MB. Keep OCR/embedding work for separate
    # uploads from overlapping and multiplying the peak memory footprint.
    with _INGESTION_LOCK:
        _process_document(document_id, event_type)


def _process_document(document_id: str, event_type: str = "document.ingested"):
    """Process a persisted upload outside the request so large files cannot time out the browser."""
    with SessionLocal() as db:
        doc = db.get(Document, document_id)
        if doc is None or doc.status not in ("processing", "reindexing"):
            return
        try:
            raw = get(doc.object_key)
            pages = extract(doc.filename, raw)
            count, page_count = index_document(doc.org_id, doc.id, doc.filename, doc.sha256, pages)
            doc.status = "ready"
            doc.chunk_count = count
            doc.page_count = page_count
            doc.error_code = None
            db.add(AuditEvent(org_id=doc.org_id, actor_id=doc.uploaded_by, event_type=event_type,
                              resource_type="document", resource_id=doc.id,
                              metadata_json={"sha256": doc.sha256, "chunks": count}))
            db.commit()
        except Exception as exc:
            db.rollback()
            doc = db.get(Document, document_id)
            if doc is not None:
                doc.status = "ready" if doc.status == "reindexing" else "failed"
                doc.error_code = type(exc).__name__[:60]
                db.commit()
            logging.exception("ingestion failed document=%s", document_id)


@app.post("/v1/documents",status_code=202)
async def upload(background_tasks:BackgroundTasks,file:UploadFile=File(...),p=Depends(principal),db:Session=Depends(get_db)):
    allowed={"pdf":"application/pdf","docx":"application/vnd.openxmlformats-officedocument.wordprocessingml.document","txt":"text/plain","md":"text/markdown"}
    name=(file.filename or "upload").replace("\\","/").split("/")[-1]
    ext=name.rsplit(".",1)[-1].lower() if "." in name else ""
    if ext not in allowed: raise HTTPException(415,"Allowed types: PDF, DOCX, TXT, MD")
    data=await file.read(settings.max_upload_mb*1024*1024+1)
    if len(data)>settings.max_upload_mb*1024*1024: raise HTTPException(413,"Upload too large")
    sha=hashlib.sha256(data).hexdigest()
    existing=db.scalar(select(Document).where(Document.org_id==p["org_id"],Document.sha256==sha))
    if existing and existing.status != "failed":
        return {"id":existing.id,"status":existing.status,"deduplicated":True}
    if existing:
        # Re-uploading the same failed file is an explicit retry. Re-store it in
        # case the previous request died between creating the row and S3 upload.
        doc = existing
        doc.status = "processing"
        doc.error_code = None
        db.commit()
    else:
        doc=Document(org_id=p["org_id"],uploaded_by=p["user"].id,filename=name,mime_type=allowed[ext],byte_size=len(data),sha256=sha,object_key=f"{p['org_id']}/{uuid.uuid4()}/{name}",status="processing")
        db.add(doc); db.commit(); db.refresh(doc)
    try:
        put(doc.object_key,data,doc.mime_type)
        background_tasks.add_task(_ingest_document, doc.id)
    except Exception as exc:
        doc.status="failed"; doc.error_code=type(exc).__name__[:60]; db.commit()
        logging.exception("document storage failed document=%s",doc.id)
        raise HTTPException(502,"Could not store the document. Check Supabase Storage credentials and retry.") from exc
    return {"id":doc.id,"status":"processing","chunks":0,"pages":None}

@app.get("/v1/documents")
def documents(p=Depends(principal),db:Session=Depends(get_db)):
    rows=db.scalars(select(Document).where(Document.org_id==p["org_id"]).order_by(Document.created_at.desc())).all()
    return [{"id":d.id,"filename":d.filename,"status":d.status,"error_code":d.error_code,
             "chunks":d.chunk_count,"pages":d.page_count,"created_at":d.created_at} for d in rows]

@app.post("/v1/documents/{document_id}/reindex", status_code=202)
def reindex_document(document_id:str,background_tasks:BackgroundTasks,p=Depends(principal),db:Session=Depends(get_db)):
    doc=db.scalar(select(Document).where(Document.id==document_id,Document.org_id==p["org_id"]))
    if not doc: raise HTTPException(404,"Document not found")
    if doc.status not in ("ready", "failed"):
        raise HTTPException(409,"Document is already processing")
    previous_index_exists = has_active_document_index(doc.org_id, doc.id)
    # Keep an existing generation searchable while retrying. A never-indexed
    # failed upload stays processing so a second failure remains clearly failed.
    doc.status = "reindexing" if previous_index_exists else "processing"
    db.commit()
    background_tasks.add_task(_ingest_document, doc.id,
                              "document.reindexed" if previous_index_exists else "document.retry")
    return {"id":doc.id,"status":doc.status,"chunks":doc.chunk_count,"pages":doc.page_count}

@app.post("/v1/chat")
def chat(body:ChatIn,p=Depends(principal),db:Session=Depends(get_db)):
    conv=db.get(Conversation,body.conversation_id) if body.conversation_id else None
    if conv and (conv.org_id!=p["org_id"] or conv.user_id!=p["user"].id): raise HTTPException(404,"Conversation not found")
    if not conv: conv=Conversation(org_id=p["org_id"],user_id=p["user"].id,title=body.question[:80]); db.add(conv); db.flush()
    history=[]
    if body.conversation_id:
        previous=db.scalars(select(Message).where(Message.conversation_id==conv.id,Message.org_id==p["org_id"]).order_by(Message.created_at.desc()).limit(8)).all()
        history=[{"role":m.role,"content":m.content} for m in reversed(previous)]
    selected_ids=None
    if body.document_ids:
        selected=db.scalars(select(Document).where(Document.id.in_(body.document_ids),Document.org_id==p["org_id"],Document.status.in_(["ready", "reindexing"]))).all()
        if len(selected)!=len(set(body.document_ids)): raise HTTPException(404,"One or more selected documents are unavailable")
        selected_ids=[d.id for d in selected]
    try: result=answer(p["org_id"],body.question,history=history,document_ids=selected_ids)
    except RuntimeError as exc: raise HTTPException(503,str(exc)) from exc
    db.add(Message(org_id=p["org_id"],conversation_id=conv.id,role="user",content=body.question))
    db.add(Message(org_id=p["org_id"],conversation_id=conv.id,role="assistant",content=result["answer"],citations=result["citations"]))
    db.commit()
    return {"conversation_id":conv.id,**result}

@app.get("/v1/conversations/{conversation_id}/messages")
def messages(conversation_id:str,p=Depends(principal),db:Session=Depends(get_db)):
    conv=db.scalar(select(Conversation).where(Conversation.id==conversation_id,Conversation.org_id==p["org_id"],Conversation.user_id==p["user"].id))
    if not conv: raise HTTPException(404,"Conversation not found")
    rows=db.scalars(select(Message).where(Message.conversation_id==conv.id).order_by(Message.created_at)).all()
    return [{"id":m.id,"role":m.role,"content":m.content,"citations":m.citations,"created_at":m.created_at} for m in rows]

@app.post("/v1/approvals",status_code=202)
def create_approval(action:str,payload:dict,p=Depends(principal),db:Session=Depends(get_db)):
    if action not in {"export_summary"}: raise HTTPException(400,"Action not allowlisted")
    tid=str(uuid.uuid4()); row=Approval(org_id=p["org_id"],requested_by=p["user"].id,action=action,payload=payload,thread_id=tid)
    db.add(row); db.flush(); begin(graph,tid,action,payload); db.commit()
    return {"id":row.id,"status":"pending"}

@app.get("/v1/approvals")
def approvals(p=Depends(principal),db:Session=Depends(get_db)):
    rows=db.scalars(select(Approval).where(Approval.org_id==p["org_id"]).order_by(Approval.created_at.desc())).all()
    return [{"id":a.id,"action":a.action,"payload":a.payload,"status":a.status,"created_at":a.created_at} for a in rows]

@app.post("/v1/approvals/{approval_id}/decision")
def approval_decision(approval_id:str,body:ApprovalIn,p=Depends(require_role("owner","admin")),db:Session=Depends(get_db)):
    row=db.scalar(select(Approval).where(Approval.id==approval_id,Approval.org_id==p["org_id"]))
    if not row: raise HTTPException(404,"Approval not found")
    if row.status!="pending": raise HTTPException(409,"Approval already decided")
    decide(graph,row.thread_id,body.approved,body.note)
    row.status="approved" if body.approved else "rejected"; row.decided_by=p["user"].id; row.decision_note=body.note; row.decided_at=datetime.now(timezone.utc)
    db.add(AuditEvent(org_id=p["org_id"],actor_id=p["user"].id,event_type="approval.decided",resource_type="approval",resource_id=row.id,metadata_json={"approved":body.approved}))
    db.commit(); return {"id":row.id,"status":row.status}


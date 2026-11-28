import app.rag as rag
from app.config import settings

class FakeResponse:
    status_code = 200
    def raise_for_status(self): pass
    def json(self):
        return {"candidates":[{"content":{"parts":[{"text":"Grounded response [1]."}]}}]}

def test_gemini_uses_server_side_key_and_parses_answer(monkeypatch):
    monkeypatch.setattr(settings,"gemini_api_key","test-secret")
    seen={}
    def fake_post(url, **kwargs):
        seen["url"]=url; seen.update(kwargs); return FakeResponse()
    monkeypatch.setattr(rag.httpx,"post",fake_post)
    text,model=rag.generate_gemini("QUESTION: what is it?")
    assert text=="Grounded response [1]."
    assert model=="gemini-3.5-flash-lite"
    assert seen["headers"]["x-goog-api-key"]=="test-secret"
    assert "test-secret" not in seen["url"]

def test_gemini_requires_key(monkeypatch):
    monkeypatch.setattr(settings,"gemini_api_key",None)
    try:
        rag.generate_gemini("hello")
    except RuntimeError as exc:
        assert "GEMINI_API_KEY" in str(exc)
    else:
        raise AssertionError("must reject missing API key")

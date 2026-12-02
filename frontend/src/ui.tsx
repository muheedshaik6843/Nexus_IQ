import { useEffect, useState } from 'react';

const API = import.meta.env.VITE_API_URL || 'http://localhost:8000';
type Doc = { id: string; filename: string; status: string; error_code?: string | null; chunks: number; pages: number | null };
type Cite = { number: number; filename: string; page: number | null; location?: string; excerpt: string; score: number };
type Msg = { role: string; content: string; citations?: Cite[] };
type AuthMode = 'signin' | 'signup';

function BrandMark() {
  return <span className="brand-mark" aria-hidden="true"><span /></span>;
}

function App() {
  const [token, setToken] = useState(localStorage.getItem('token') || '');
  const [authMode, setAuthMode] = useState<AuthMode>('signin');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [workspaceName, setWorkspaceName] = useState('');
  const [accountEmail, setAccountEmail] = useState('');
  const [accountWorkspace, setAccountWorkspace] = useState('');
  const [docs, setDocs] = useState<Doc[]>([]);
  const [selectedDocs, setSelectedDocs] = useState<string[]>([]);
  const [question, setQuestion] = useState('');
  const [messages, setMessages] = useState<Msg[]>([]);
  const [conversationId, setConversationId] = useState('');
  const [status, setStatus] = useState<{ llm_mode: string; model: string; provider_ready: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function request(path: string, init: RequestInit = {}, retries = 3) {
   let response: Response | undefined;
   let lastError: unknown;
   for (let attempt = 0; attempt < retries; attempt++) {
     try {
       response = await fetch(API + path, {
         ...init,
         headers: { ...(init.headers || {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
       });
       break;
     } catch (err) {
       lastError = err;
       if (attempt < retries - 1) {
         await new Promise(r => setTimeout(r, 1500 * (attempt + 1)));
         continue;
       }
     }
   }
   if (!response) {
     throw new Error('The API is unreachable. Render free services spin down after inactivity — wait a moment, then try again.');
   }
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      if (response.status === 401 && token) {
        localStorage.removeItem('token');
        setToken('');
        setError('Your session expired. Sign in again to continue.');
      }
      throw new Error(body.detail || `HTTP ${response.status}`);
    }
    return response.json();
  }

  async function authenticate(event: React.FormEvent) {
    event.preventDefault();
    setError('');
    setBusy(true);
    const isSignup = authMode === 'signup';
    try {
      const payload = isSignup
        ? { email, password, workspace_name: workspaceName }
        : { email, password };
      const result = await request(isSignup ? '/v1/auth/signup' : '/v1/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      localStorage.setItem('token', result.access_token);
      setToken(result.access_token);
      setPassword('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function refresh() {
    try {
      const [documents, provider, account] = await Promise.all([request('/v1/documents'), request('/v1/status'), request('/v1/me')]);
      setDocs(documents);
      setStatus(provider);
      setAccountEmail(account.email);
      setAccountWorkspace(account.organization_name);
    } catch (reason) {
      if (token && !localStorage.getItem('token')) return;
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  useEffect(() => { if (token) void refresh(); }, [token]);

  useEffect(() => {
    if (!token || !docs.some(document => ['processing', 'reindexing'].includes(document.status))) return;
    const timer = window.setInterval(() => { void refresh(); }, 3000);
    return () => window.clearInterval(timer);
  }, [token, docs]);

  async function upload(file?: File) {
    if (!file) return;
    setBusy(true);
    setError('');
    try {
      const data = new FormData();
      data.append('file', file);
      await request('/v1/documents', { method: 'POST', body: data });
      await refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function reindex(id: string) {
    setBusy(true);
    setError('');
    try {
      await request(`/v1/documents/${id}/reindex`, { method: 'POST' });
      await refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  function toggleDoc(id: string) {
    setSelectedDocs(current => current.includes(id) ? current.filter(value => value !== id) : [...current, id]);
  }

  async function ask(event: React.FormEvent) {
    event.preventDefault();
    if (!question.trim() || busy) return;
    const currentQuestion = question.trim();
    setQuestion('');
    setMessages(current => [...current, { role: 'user', content: currentQuestion }]);
    setBusy(true);
    setError('');
    try {
      const result = await request('/v1/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: currentQuestion, conversation_id: conversationId || null, document_ids: selectedDocs }),
      });
      setConversationId(result.conversation_id);
      setMessages(current => [...current, { role: 'assistant', content: result.answer, citations: result.citations }]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  const providerLabel = status?.llm_mode === 'nvidia'
    ? `NVIDIA · ${status.model}`
    : status?.llm_mode === 'gemini'
      ? `Gemini · ${status.model}`
      : status?.llm_mode === 'mock' ? 'Demo mode' : status?.model || 'Connecting';

  if (!token) {
    const isSignup = authMode === 'signup';
    return (
      <main className="auth-shell">
        <section className="auth-story">
          <div className="auth-brand"><BrandMark /><span>NexusIQ</span></div>
          <div className="story-copy">
            <div className="eyebrow"><span className="eyebrow-dot" /> YOUR KNOWLEDGE, IN FOCUS</div>
            <h1>Make every document<br /><em>easy to understand.</em></h1>
            <p>Bring your team’s knowledge together. Ask naturally, get grounded answers, and follow every insight back to its source.</p>
            <div className="story-visual" aria-hidden="true">
              <div className="orbit orbit-one" /><div className="orbit orbit-two" />
              <div className="visual-core"><BrandMark /></div>
              <span className="float-card float-card-a">✦ &nbsp; Answer grounded in your sources</span>
              <span className="float-card float-card-b"><i /> Documents connected</span>
              <span className="visual-line line-a" /><span className="visual-line line-b" />
            </div>
          </div>
          <div className="story-foot"><span>Private by workspace</span><span>Built for clear answers</span></div>
        </section>
        <section className="auth-panel glass-panel shadow-medium">
          <div className="auth-panel-top"><span>Workspace intelligence</span><span className="secure-label"><span /> Secure access</span></div>
          <form className="auth-card glass-card" onSubmit={authenticate}>
            <div className="auth-heading">
              <div className="auth-icon"><BrandMark /></div>
              <p className="eyebrow">{isSignup ? 'GET STARTED' : 'WELCOME BACK'}</p>
              <h2>{isSignup ? 'Create your workspace' : 'Sign in to NexusIQ'}</h2>
              <p className="auth-subtitle">{isSignup ? 'Set up your private knowledge space in a moment.' : 'Pick up where your team’s knowledge lives.'}</p>
            </div>
            {isSignup && <label className="field"><span>Workspace name</span><input autoComplete="organization" placeholder="e.g. Acme Research" value={workspaceName} onChange={event => setWorkspaceName(event.target.value)} minLength={2} maxLength={120} required /></label>}
            <label className="field"><span>Work email</span><input type="email" autoComplete="email" placeholder="you@company.com" value={email} onChange={event => setEmail(event.target.value)} maxLength={320} required /></label>
            <label className="field"><span>Password</span><input type="password" autoComplete={isSignup ? 'new-password' : 'current-password'} placeholder={isSignup ? 'At least 12 characters' : 'Enter your password'} value={password} onChange={event => setPassword(event.target.value)} minLength={isSignup ? 12 : 1} maxLength={128} required /></label>
            {isSignup && <p className="password-hint">Use 12 or more characters to help protect your workspace.</p>}
            {error && <div className="form-error" role="alert">{error}</div>}
            <button className="primary-button auth-submit btn-glass" disabled={busy}>{busy ? 'Please wait…' : isSignup ? 'Create account' : 'Sign in'}<span aria-hidden="true">↗</span></button>
            <div className="auth-switch"><span>{isSignup ? 'Already have an account?' : 'New to NexusIQ?'}</span><button type="button" onClick={() => { setAuthMode(isSignup ? 'signin' : 'signup'); setError(''); }}>{isSignup ? 'Sign in' : 'Create account'}</button></div>
          </form>
          <div className="auth-panel-foot">By continuing, you’ll create a separate workspace for your documents.</div>
        </section>
      </main>
    );
  }

  return (
    <main className="app-shell">
      <aside className="sidebar glass-panel shadow-medium">
        <a className="app-brand" href="#top"><BrandMark /><span>NexusIQ</span></a>
        <div className="workspace-switch"><span className="workspace-avatar">{(accountWorkspace || workspaceName || 'N')[0].toUpperCase()}</span><span><b>{accountWorkspace || workspaceName || 'Knowledge space'}</b><small>{accountEmail || 'Private workspace'}</small></span><span className="switch-chevron">⌄</span></div>
        <div className="sidebar-section-title"><span>LIBRARY</span><button className="icon-button btn-glass" title="Refresh documents" onClick={() => void refresh()}>↻</button></div>
        <label className="upload-card glass-card">
          <span className="upload-symbol">＋</span><span><b>{busy ? 'Working…' : 'Add documents'}</b><small>PDF, Word, text, Markdown</small></span>
          <input type="file" accept=".pdf,.docx,.txt,.md" disabled={busy} onChange={event => { void upload(event.target.files?.[0]); event.currentTarget.value = ''; }} />
        </label>
        <div className="document-heading"><span>YOUR DOCUMENTS</span><span className="count-pill">{docs.length}</span></div>
        <p className="sidebar-note">Choose sources to focus your next answer. With none selected, NexusIQ searches everything.</p>
        <div className="document-list">
          {docs.length === 0 && <div className="document-empty">Your library is ready.<br />Add a document to begin.</div>}
          {docs.map(document => (
            <article className={`document-row glass-card ${selectedDocs.includes(document.id) ? 'is-selected' : ''}`} key={document.id}>
              <label className="document-select"><input type="checkbox" checked={selectedDocs.includes(document.id)} onChange={() => toggleDoc(document.id)} /><span className="file-glyph">▤</span><span className="document-name"><b title={document.filename}>{document.filename}</b><small title={document.error_code || undefined}>{document.status === 'ready' ? `${document.chunks} passages` : document.status === 'failed' ? `Failed — click ↻ to retry` : document.status}</small></span></label>
              {['ready', 'failed'].includes(document.status) && <button className="row-action btn-glass" title={document.status === 'failed' ? 'Retry processing from stored upload' : 'Re-read document'} aria-label={`${document.status === 'failed' ? 'Retry' : 'Re-read'} ${document.filename}`} disabled={busy} onClick={() => void reindex(document.id)}>↻</button>}
            </article>
          ))}
        </div>
        <div className="sidebar-bottom"><div className="provider-status"><span className={`status-dot ${status?.provider_ready ? 'is-live' : ''}`} /><span><b>{status?.provider_ready ? 'AI ready' : 'Connecting to AI'}</b><small>{providerLabel}</small></span></div><button className="signout-button btn-glass" onClick={() => { localStorage.removeItem('token'); setToken(''); setDocs([]); setMessages([]); setConversationId(''); }}>Sign out <span>↗</span></button></div>
      </aside>

      <section className="workspace" id="top">
        <header className="workspace-header"><div className="breadcrumb"><span>{accountWorkspace || workspaceName || 'Workspace'}</span><span className="crumb-slash">/</span><b>Ask</b></div><div className="header-actions"><span className="header-live"><i /> Private workspace</span><span className="user-avatar">{(accountEmail || email || 'U')[0].toUpperCase()}</span></div></header>
        <div className="workspace-main glass-card">
          <div className="page-intro"><div className="eyebrow"><span className="eyebrow-dot" /> YOUR KNOWLEDGE ASSISTANT</div><h1>Ask your workspace.</h1><p>Get clear answers from your documents, with sources you can trust.</p></div>
          {status?.llm_mode === 'nvidia' && !status.provider_ready && <div className="notice">The AI provider is not configured yet. Add NVIDIA_API_KEY to the project environment and restart the API.</div>}
          <div className="conversation" aria-live="polite">
            {messages.length === 0 ? (
              <div className="welcome-state"><div className="welcome-orb"><BrandMark /></div><h2>What would you like to know?</h2><p>Ask a question, compare ideas, or find a detail hidden in your files.</p><div className="suggestion-list"><button className="btn-glass" onClick={() => setQuestion('Summarize the key points in my documents')}>Summarize my documents <span>↗</span></button><button className="btn-glass" onClick={() => setQuestion('What are the main topics covered?')}>Find the main topics <span>↗</span></button><button className="btn-glass" onClick={() => setQuestion('Compare the key recommendations across my documents')}>Compare recommendations <span>↗</span></button></div></div>
            ) : messages.map((message, index) => (
              <article className={`message-row-card message ${message.role}`} key={`${index}-${message.role}`}>
                <div className="message-avatar">{message.role === 'assistant' ? <BrandMark /> : (accountEmail[0] || email[0] || 'U').toUpperCase()}</div>
                <div className="message-body message-glass"><span className="message-label">{message.role === 'assistant' ? 'NexusIQ' : 'You'}</span><p>{message.content}</p>{message.citations?.length ? <div className="citation-list"><span className="citation-label">SOURCES · {message.citations.length}</span>{message.citations.map(citation => <details className="citation" key={citation.number}><summary><span className="citation-number">{String(citation.number).padStart(2, '0')}</span><span><b>{citation.filename}</b><small>{citation.location || `Page ${citation.page ?? '—'}`}</small></span><span className="citation-chevron">⌄</span></summary><blockquote>{citation.excerpt}</blockquote></details>)}</div> : null}</div>
              </article>
            ))}
            {busy && <div className="thinking"><span className="thinking-dots"><i /><i /><i /></span><span>{docs.length && messages[messages.length - 1]?.role === 'user' ? 'Searching your sources…' : 'Reading document…'}</span></div>}
          </div>
          {error && <div className="notice error-notice" role="alert">{error}<button onClick={() => setError('')} aria-label="Dismiss message">×</button></div>}
          <form className="composer" onSubmit={ask}><div className="composer-top"><textarea value={question} onChange={event => setQuestion(event.target.value)} onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} placeholder="Ask anything about your documents…" rows={2} /><button className="send-button btn-glass" disabled={busy || !question.trim()} aria-label="Send question">↑</button></div><div className="composer-bottom"><span><kbd>↵</kbd> to ask <span className="hint-separator">·</span> <kbd>shift ↵</kbd> for a new line</span><span>{selectedDocs.length ? `${selectedDocs.length} source${selectedDocs.length > 1 ? 's' : ''} selected` : 'Searching all documents'}</span></div></form>
          <footer className="workspace-foot">NexusIQ can make mistakes. Verify important details in the cited source.</footer>
        </div>
      </section>
    </main>
  );
}

export default App;


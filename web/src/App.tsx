import { FormEvent, KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "./api";

type User = { id: number; username: string; role: "reader" | "editor" | "admin"; disabled?: boolean };
type DocumentRow = {
  id: number;
  title: string;
  authors: string;
  year: string;
  tags: string;
  category?: string;
  kind?: string;
  direction?: string;
  keywords?: string;
  origin?: string;
  doi?: string;
  understanding?: UnderstandingItem[];
  understanding_checked?: boolean;
  file_present?: boolean;
  collections?: string[];
  status: string;
  quality: string;
  error: string;
  char_count: number;
  original_name: string;
  updated_at: string;
};
type UnderstandingItem = { kind: string; text: string; evidence: string; page: number };
type Chunk = { id: number; page_start: number; page_end: number; text: string; is_reference: boolean };
const UNDERSTANDING_LABELS: Record<string, string> = {
  question: "研究问题",
  method: "方法",
  data: "数据",
  result: "结果",
  claim: "主张",
};
type Hit = {
  chunk_id: number;
  document_id: number;
  title: string;
  authors: string;
  year: string;
  page_start: number;
  page_end: number;
  excerpt: string;
  score: number;
  is_reference: boolean;
};
type Version = {
  snapshot_id: number | null;
  published_at: string | null;
  note?: string;
  embedding_model?: string;
  llm_enabled?: boolean;
};
type Snapshot = { id: number; note: string; created_at: string; document_count: number; chunk_count: number; current: boolean };
type Job = { id: number; type?: string; document_id: number | null; status: string; error: string };
type View = "home" | "library" | "search" | "ask" | "materials" | "admin" | "settings";
type Note = { id: number; body: string };
type Pack = { id: number; title: string; purpose: string; items?: MaterialItem[] };
type MaterialItem = {
  id: number;
  section: string;
  excerpt: string;
  title: string;
  authors: string;
  year: string;
  page_start: number;
  in_current_version: boolean;
  title_changed: boolean;
  current_title: string;
  note?: string;
};

function originLabel(value?: string) {
  if (value === "internal") return "内部";
  if (value === "external") return "外部";
  return "未标注";
}

const STATUS: Record<string, string> = {
  uploaded: "已上传",
  processing: "处理中",
  pending_publish: "待发布",
  published: "已发布",
  stale: "有新稿",
  failed: "失败",
  withdrawn: "已撤下",
};

function formatTime(value?: string | null) {
  if (!value) return "尚未发布";
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(new Date(value));
}

function messageOf(error: unknown) {
  return error instanceof ApiError ? error.message : "没有完成这次操作";
}

function Mark() {
  return (
    <svg className="mark" viewBox="0 0 48 48" aria-hidden="true">
      <rect x="5" y="8" width="24" height="32" rx="2" fill="none" stroke="currentColor" strokeWidth="1.6" />
      <path d="M15 8v32M5 20h24" fill="none" stroke="currentColor" strokeWidth="1.2" />
      <path d="M31 16c8 1.5 12 8 12 16-8-.4-13-6-12-13z" fill="currentColor" />
    </svg>
  );
}

function NavIcon({ name }: { name: View }) {
  const paths: Record<View, string> = {
    home: "M5 12h14M5 7h9M5 17h11",
    library: "M4 5h7v14H4zM13 8h7v11h-7",
    search: "M14 14l4 4M6 10.5a4.5 4.5 0 1 1 9 0 4.5 4.5 0 0 1-9 0",
    ask: "M4 6h16v9H8l-4 3z",
    materials: "M5 4h10l4 4v12H5zM9 12h6M9 16h4",
    admin: "M12 4v4M12 16v4M4 12h4M16 12h4M7.5 7.5l2 2M14.5 14.5l2 2M16.5 7.5l-2 2M9.5 14.5l-2 2",
    settings: "M12 8a3 3 0 1 0 0 6 3 3 0 0 0 0-6M12 3v2M12 19v2M4 12H2M22 12h-2M6 6l1.5 1.5M16.5 16.5L18 18M18 6l-1.5 1.5M7.5 16.5L6 18",
  };
  return (
    <svg className="nav-ico" viewBox="0 0 24 24" aria-hidden="true">
      <path d={paths[name]} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function App() {
  const [screen, setScreen] = useState<"loading" | "setup" | "login" | "app">("loading");
  const [user, setUser] = useState<User | null>(null);
  const [authRequired, setAuthRequired] = useState(false);

  useEffect(() => {
    api<{ auth_required: boolean }>("/api/meta")
      .then(async (meta) => {
        setAuthRequired(meta.auth_required);
        if (!meta.auth_required) {
          const me = await api<User>("/api/me");
          setUser(me);
          setScreen("app");
          return;
        }
        const setup = await api<{ needs_setup: boolean }>("/api/setup");
        if (setup.needs_setup) {
          setScreen("setup");
          return;
        }
        const me = await api<User>("/api/me");
        setUser(me);
        setScreen("app");
      })
      .catch(() => setScreen("login"));
  }, []);

  if (screen === "loading") {
    return (
      <main className="boot">
        <Mark />
        <p>正在打开文献库…</p>
      </main>
    );
  }
  if (screen === "setup" || screen === "login") {
    return (
      <AuthScreen
        mode={screen}
        onDone={(next) => {
          setUser(next);
          setScreen("app");
        }}
      />
    );
  }
  if (!user) return null;
  return <Shell user={user} authRequired={authRequired} onLogout={() => { setUser(null); setScreen("login"); }} />;
}

function AuthScreen({ mode, onDone }: { mode: "setup" | "login"; onDone: (user: User) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const path = mode === "setup" ? "/api/setup" : "/api/login";
      const user = await api<User>(path, {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      onDone(user);
    } catch (reason) {
      setError(messageOf(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="gate">
      <section className="gate-story">
        <div>
          <Mark />
          <h1>文献<br />材料库</h1>
          <p>把论文、报告和其他文档收成可检索、可引用的材料。写东西时能回到原文的某一页，而不是只得到一段没有出处的话。</p>
        </div>
        <div className="gate-note">本机应用 · 发布后的版本彼此独立</div>
      </section>
      <section className="gate-panel">
        <form className="panel-card" onSubmit={submit}>
          <h2>{mode === "setup" ? "创建管理员" : "进入文献库"}</h2>
          <p className="lede">
            {mode === "setup"
              ? "这是第一次打开。管理员负责发布文献版本和添加其他使用者。"
              : "使用已经创建的账号继续。检索和问答会钉住你进入时的文献版本。"}
          </p>
          {error ? <div className="error">{error}</div> : null}
          <label>
            <span>账号</span>
            <input value={username} onChange={(event) => setUsername(event.target.value)} autoFocus />
          </label>
          <label>
            <span>密码</span>
            <input type="password" value={password} onChange={(event) => setPassword(event.target.value)} />
          </label>
          <button className="primary" disabled={busy || username.length < 2 || password.length < 8}>
            {mode === "setup" ? "创建并进入" : "进入"}
          </button>
        </form>
      </section>
    </main>
  );
}

function Shell({ user, authRequired, onLogout }: { user: User; authRequired: boolean; onLogout: () => void }) {
  const [view, setView] = useState<View>("home");
  const [searchSeed, setSearchSeed] = useState("");
  const [askSeed, setAskSeed] = useState("");
  const [chatEpoch, setChatEpoch] = useState(0);
  const [chatReady, setChatReady] = useState(false);
  const [version, setVersion] = useState<Version | null>(null);
  const [reading, setReading] = useState<{ id: number; page: number } | null>(null);

  function refreshVersion() {
    api<Version>("/api/version").then(setVersion).catch(() => undefined);
  }

  useEffect(() => { refreshVersion(); }, []);

  function openDocument(id: number, page = 1) {
    setReading({ id, page });
    setView("library");
  }

  function openAsk(question = "") {
    if (question) {
      setAskSeed(question);
      setChatEpoch((current) => current + 1);
    }
    setChatReady(true);
    setView("ask");
  }

  function newChat() {
    setAskSeed("");
    setChatEpoch((current) => current + 1);
    setChatReady(true);
    setView("ask");
  }

  const titles: Record<View, string> = {
    home: "开始",
    library: reading ? "文献" : "文献库",
    search: "检索",
    ask: "问答",
    materials: "材料包",
    admin: "管理",
    settings: "设置",
  };

  return (
    <div className="shell">
      <aside className="side">
        <div className="brand">
          <Mark />
          <div>
            <strong>文献材料库</strong>
            <small>{authRequired ? user.username : "本机窗口"}</small>
          </div>
        </div>
        <nav className="nav">
          <button className={view === "home" ? "active" : ""} onClick={() => setView("home")}><NavIcon name="home" />开始</button>
          <button className={view === "library" ? "active" : ""} onClick={() => { setReading(null); setView("library"); }}><NavIcon name="library" />文献库</button>
          <button className={view === "search" ? "active" : ""} onClick={() => { setSearchSeed(""); setView("search"); }}><NavIcon name="search" />检索</button>
          <button className={view === "ask" ? "active" : ""} onClick={() => openAsk()}><NavIcon name="ask" />问答</button>
          <button className={view === "materials" ? "active" : ""} onClick={() => setView("materials")}><NavIcon name="materials" />材料包</button>
          {user.role === "admin" ? (
            <button className={view === "admin" ? "active" : ""} onClick={() => setView("admin")}><NavIcon name="admin" />管理</button>
          ) : null}
          {user.role === "admin" ? (
            <button className={view === "settings" ? "active" : ""} onClick={() => setView("settings")}><NavIcon name="settings" />设置</button>
          ) : null}
        </nav>
        <div className="side-foot">
          <small>{version?.llm_enabled ? "研究代理" : "摘录模式"}</small>
          <b>{version?.embedding_model || "local-ngram"}</b>
          <small>文献版本 {formatTime(version?.published_at)}</small>
          {authRequired ? (
            <button className="linkish" onClick={() => api("/api/logout", { method: "POST" }).finally(onLogout)}>退出</button>
          ) : null}
        </div>
      </aside>
      <section className="main">
        <header className="top">
          <div>
            <p className="kicker">文献材料库</p>
            <h1>{titles[view]}</h1>
          </div>
          <div className="top-actions">
            {view === "ask" ? <button className="ghost" type="button" onClick={newChat}>新对话</button> : null}
            <div className="version">
              <span>当前文献版本</span>
              <b>{version?.snapshot_id ? `#${version.snapshot_id} · ${formatTime(version.published_at)}` : "尚未发布"}</b>
            </div>
          </div>
        </header>
        <div className={view === "ask" ? "content chat-view" : "content"}>
          {view === "home" ? (
            <ClientHome
              onOpen={openDocument}
              onSearch={(query) => { setSearchSeed(query); setView("search"); }}
              onAsk={openAsk}
            />
          ) : null}
          {view === "library" && reading ? (
            <Reader
              user={user}
              documentId={reading.id}
              page={reading.page}
              onBack={() => setReading(null)}
              onPage={(page) => setReading({ id: reading.id, page })}
            />
          ) : null}
          {view === "library" && !reading ? (
            <Library user={user} onOpen={openDocument} onPublished={refreshVersion} />
          ) : null}
          {view === "search" ? <Search key={searchSeed || "search"} initialQuery={searchSeed} onOpen={openDocument} /> : null}
          {chatReady ? (
            <div className={view === "ask" ? "chat-slot" : "chat-slot is-hidden"}>
              <Ask key={chatEpoch} initialQuestion={askSeed} onOpen={openDocument} />
            </div>
          ) : null}
          {view === "materials" ? <Materials /> : null}
          {view === "admin" ? <Admin authRequired={authRequired} onChanged={refreshVersion} /> : null}
          {view === "settings" ? <Settings /> : null}
        </div>
      </section>
    </div>
  );
}

function ClientHome({
  onOpen, onSearch, onAsk,
}: {
  onOpen: (id: number, page?: number) => void;
  onSearch: (query: string) => void;
  onAsk: (question: string) => void;
}) {
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [query, setQuery] = useState("");
  const [question, setQuestion] = useState("");

  useEffect(() => {
    api<DocumentRow[]>("/api/documents").then(setDocuments).catch(() => setDocuments([]));
  }, []);

  const publishedAll = documents.filter((item) => item.status === "published");
  const published = publishedAll.slice(0, 8);

  return (
    <div className="client-home">
      <section className="client-ask">
        <p className="kicker">本机客户端</p>
        <h2>向已发布的材料提问</h2>
        <p className="lede">问题会在已发布文献里找依据，并带回原文页码。这不是自动写成的综述。</p>
        <form className="ask-form" onSubmit={(event) => { event.preventDefault(); if (question.trim()) onAsk(question.trim()); }}>
          <textarea value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="例如：这些材料如何描述方法和数据？" />
          <button className="primary" type="submit">提问</button>
        </form>
        <form className="searchbox" onSubmit={(event) => { event.preventDefault(); if (query.trim()) onSearch(query.trim()); }}>
          <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="或按术语、句子检索" />
          <button className="ghost" type="submit">检索</button>
        </form>
      </section>
      <aside className="home-rail">
        <div className="rail-head">
          <p className="kicker">已发布文献</p>
          <b>{publishedAll.length}</b>
        </div>
        {published.length === 0 ? <p className="quiet">文献还在处理，或还没有发布。</p> : null}
        <div className="list">
          {published.map((item) => (
            <button key={item.id} className="doc" onClick={() => onOpen(item.id, 1)}>
              <strong>{item.title}</strong>
              <span className="stamp published">已发布</span>
              <em>{[originLabel(item.origin), item.category, item.year].filter((part) => part && part !== "未标注").join(" · ") || item.original_name}</em>
            </button>
          ))}
        </div>
      </aside>
    </div>
  );
}

function Library({ user, onOpen, onPublished }: { user: User; onOpen: (id: number, page?: number) => void; onPublished: () => void }) {
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [error, setError] = useState("");
  const [hot, setHot] = useState(false);
  const [query, setQuery] = useState("");
  const [origin, setOrigin] = useState("");
  const canEdit = user.role !== "reader";
  const pending = documents.filter((item) => item.status === "pending_publish" || item.status === "stale").length;
  const shown = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const rows = documents.filter((item) => {
      const current = item.origin || "";
      if (origin === "unset" && current) return false;
      if (origin && origin !== "unset" && current !== origin) return false;
      if (!needle) return true;
      const haystack = [
        originLabel(item.origin), item.doi, item.category, item.kind, item.direction, item.title, item.keywords,
        item.authors, item.year, item.tags, item.original_name, ...(item.collections || []),
      ].filter(Boolean).join(" ").toLowerCase();
      return haystack.includes(needle);
    });
    return rows.sort((left, right) =>
      `${left.category || ""}${left.kind || ""}${left.title}`.localeCompare(
        `${right.category || ""}${right.kind || ""}${right.title}`,
        "zh",
      ));
  }, [documents, query, origin]);

  function assignOrigin(id: number, value: string) {
    api<DocumentRow>(`/api/documents/${id}`, { method: "PATCH", body: JSON.stringify({ origin: value }) })
      .then(() => load())
      .catch((reason) => setError(messageOf(reason)));
  }

  function load() {
    api<DocumentRow[]>("/api/documents").then(setDocuments).catch((reason) => setError(messageOf(reason)));
  }

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 2000);
    return () => window.clearInterval(timer);
  }, []);

  async function send(files: FileList | File[]) {
    setError("");
    for (const file of Array.from(files)) {
      const body = new FormData();
      body.append("file", file);
      try {
        await api("/api/documents", { method: "POST", body });
      } catch (reason) {
        setError(messageOf(reason));
      }
    }
    load();
  }

  async function publish() {
    const version = await api<Version>("/api/version");
    await api("/api/publish", {
      method: "POST",
      body: JSON.stringify({ base_snapshot_id: version.snapshot_id, note: "从文献库发布" }),
    });
    onPublished();
    load();
  }

  return (
    <>
      {error ? <div className="error">{error}</div> : null}
      {canEdit ? (
        <div
          className={hot ? "drop hot" : "drop"}
          onDragOver={(event) => { event.preventDefault(); setHot(true); }}
          onDragLeave={() => setHot(false)}
          onDrop={(event) => { event.preventDefault(); setHot(false); void send(event.dataTransfer.files); }}
        >
          <div>
            <strong>放入 PDF</strong>
            <p>上传后先解析，读者要等管理员发布才能检索到。</p>
          </div>
          <label className="primary">
            选择文件
            <input hidden type="file" accept="application/pdf,.pdf" multiple onChange={(event) => { if (event.target.files) void send(event.target.files); event.target.value = ""; }} />
          </label>
        </div>
      ) : null}
      <p className="export-note">
        <a href="/api/export/endnote">导出 EndNote</a>
        <span>只含当前已发布文献的题名、作者、年份和标签。在 EndNote 中选择导入，格式为 EndNote generated XML。</span>
      </p>
      {user.role === "admin" && pending > 0 ? (
        <div className="banner">
          <span>{pending} 篇文献已解析，尚未对其他人可见。</span>
          <button className="primary" onClick={() => publish().catch((reason) => setError(messageOf(reason)))}>发布当前版本</button>
        </div>
      ) : null}
      {documents.length === 0 ? (
        <div className="empty">
          <strong>{user.role === "reader" ? "还没有已发布的文献" : "库里还没有文献"}</strong>
          上传论文 PDF 后，把它发布成一个稳定版本。
        </div>
      ) : (
        <>
          <div className="catalog-tools">
            <form className="searchbox catalog-search" onSubmit={(event) => event.preventDefault()}>
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="按来源、类别、方向、题名或关键词查找"
              />
            </form>
            <div className="filters" role="group" aria-label="按来源筛选">
              {[
                ["", "全部"],
                ["internal", "内部"],
                ["external", "外部"],
                ["unset", "未标注"],
              ].map(([value, label]) => (
                <button
                  key={label}
                  type="button"
                  className={origin === value ? "filter on" : "filter"}
                  onClick={() => setOrigin(value)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          <p className="quiet">共 {documents.length} 篇{query.trim() || origin ? `，显示 ${shown.length} 篇` : ""}。来源需手动标明，系统不根据文件名判断。</p>
          {shown.length === 0 ? (
            <div className="empty"><strong>没有匹配的文献</strong>换一个类别、方向或关键词。</div>
          ) : (
            <div className="catalog">
              <div className="catalog-head">
                <span>来源</span><span>类别</span><span>材料</span><span>方向</span><span>题名</span><span>年份</span><span>状态</span>
              </div>
              {shown.map((item) => (
                <div key={item.id} className="catalog-row">
                  {canEdit ? (
                    <select
                      className={`origin-select ${item.origin || "unset"}`}
                      aria-label={`${item.title} 的来源`}
                      value={item.origin || ""}
                      onChange={(event) => assignOrigin(item.id, event.target.value)}
                    >
                      <option value="">未标注</option>
                      <option value="internal">内部</option>
                      <option value="external">外部</option>
                    </select>
                  ) : (
                    <span className={`origin ${item.origin || "unset"}`}>{originLabel(item.origin)}</span>
                  )}
                  <span>{item.category || "—"}</span>
                  <span>{item.kind || "—"}</span>
                  <span>{item.direction || "—"}</span>
                  <button className="catalog-title" onClick={() => onOpen(item.id, 1)}>
                    <strong>{item.title}</strong>
                    {item.keywords ? <em>{item.keywords}</em> : null}
                  </button>
                  <span>{item.year || "—"}</span>
                  <span className={`stamp ${item.status}`}>{STATUS[item.status] || item.status}</span>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </>
  );
}

function Reader({
  user, documentId, page, onBack, onPage,
}: {
  user: User;
  documentId: number;
  page: number;
  onBack: () => void;
  onPage: (page: number) => void;
}) {
  const [document, setDocument] = useState<DocumentRow | null>(null);
  const [chunks, setChunks] = useState<Chunk[]>([]);
  const [notes, setNotes] = useState<Note[]>([]);
  const [note, setNote] = useState("");
  const [topic, setTopic] = useState("");
  const [error, setError] = useState("");
  const canEdit = user.role !== "reader";

  function loadNotes() {
    api<Note[]>(`/api/documents/${documentId}/notes`).then(setNotes).catch(() => setNotes([]));
  }

  useEffect(() => {
    api<DocumentRow>(`/api/documents/${documentId}`).then(setDocument).catch((reason) => setError(messageOf(reason)));
    api<Chunk[]>(`/api/documents/${documentId}/chunks`).then(setChunks).catch(() => setChunks([]));
    loadNotes();
  }, [documentId]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const updated = await api<DocumentRow>(`/api/documents/${documentId}`, {
      method: "PATCH",
      body: JSON.stringify({
        title: String(form.get("title") || ""),
        authors: String(form.get("authors") || ""),
        year: String(form.get("year") || ""),
        tags: String(form.get("tags") || ""),
        origin: String(form.get("origin") || ""),
        doi: String(form.get("doi") || ""),
      }),
    });
    setDocument(updated);
  }

  const frame = useMemo(() => `/api/documents/${documentId}/file#page=${page}`, [documentId, page]);

  return (
    <div>
      <button className="texty" onClick={onBack}>返回文献库</button>
      {error ? <div className="error">{error}</div> : null}
      {document ? (
        <div className="reader">
          <div className="reader-side">
            {canEdit ? (
              <form onSubmit={(event) => save(event).catch((reason) => setError(messageOf(reason)))}>
                <label><span>题名</span><input name="title" defaultValue={document.title} /></label>
                <label><span>作者</span><input name="authors" defaultValue={document.authors} /></label>
                <label><span>年份</span><input name="year" defaultValue={document.year} /></label>
                <label><span>标签</span><input name="tags" defaultValue={document.tags} placeholder="用逗号分开" /></label>
                <label>
                  <span>来源</span>
                  <select name="origin" defaultValue={document.origin || ""}>
                    <option value="">未标注</option>
                    <option value="internal">内部知识</option>
                    <option value="external">外部论文</option>
                  </select>
                </label>
                <label>
                  <span>DOI</span>
                  <input name="doi" defaultValue={document.doi || ""} placeholder="10.xxxx/…" />
                </label>
                <div className="row">
                  <button className="primary" type="submit">保存信息</button>
                  {document.status !== "withdrawn" ? (
                    <button className="ghost" type="button" onClick={() => api(`/api/documents/${documentId}/withdraw`, { method: "POST" }).then(() => onBack())}>从下次发布中撤下</button>
                  ) : null}
                  {document.status === "failed" ? (
                    <button className="ghost" type="button" onClick={() => api(`/api/documents/${documentId}/retry`, { method: "POST" }).then(() => onBack())}>重新解析</button>
                  ) : null}
                </div>
              </form>
            ) : (
              <>
                <h2 className="reader-title">{document.title}</h2>
                <p className="quiet">{[originLabel(document.origin), document.authors, document.year, document.doi].filter(Boolean).join(" · ")}</p>
              </>
            )}
            <Understanding
              document={document}
              canEdit={canEdit}
              onPage={onPage}
              onUpdated={setDocument}
              onError={setError}
            />
            <form className="ask-form" onSubmit={(event) => {
              event.preventDefault();
              api(`/api/documents/${documentId}/notes`, { method: "POST", body: JSON.stringify({ body: note }) })
                .then(() => { setNote(""); loadNotes(); })
                .catch((reason) => setError(messageOf(reason)));
            }}>
              <label><span>我的笔记</span><textarea value={note} onChange={(event) => setNote(event.target.value)} placeholder="只对自己可见" /></label>
              <button className="ghost" type="submit">记下</button>
            </form>
            {notes.map((item) => <p key={item.id} className="quiet">{item.body}</p>)}
            {canEdit ? (
              <form className="row" onSubmit={(event) => {
                event.preventDefault();
                api<DocumentRow>(`/api/documents/${documentId}/collections`, { method: "POST", body: JSON.stringify({ name: topic }) })
                  .then((updated) => { setDocument(updated); setTopic(""); })
                  .catch((reason) => setError(messageOf(reason)));
              }}>
                <input value={topic} onChange={(event) => setTopic(event.target.value)} placeholder="放入专题，例如 方法" />
                <button className="ghost" type="submit">加入</button>
              </form>
            ) : null}
            {document.collections?.length ? <p className="quiet">专题：{document.collections.join("、")}</p> : null}
            <div className="chunks">
              {chunks.map((chunk) => (
                <button key={chunk.id} className="chunk" onClick={() => onPage(chunk.page_start)}>
                  <small>第 {chunk.page_start}{chunk.page_end !== chunk.page_start ? `–${chunk.page_end}` : ""} 页{chunk.is_reference ? " · 参考文献" : ""}</small>
                  <p>{chunk.text.slice(0, 180)}</p>
                </button>
              ))}
            </div>
          </div>
          <div className="reader-sheet">
            {document.file_present === false ? (
              <div className="missing">
                <strong>本机还没有这份原文</strong>
                <p>
                  {document.doi
                    ? "可以按 DOI 获取出版方直接提供的开放获取 PDF。拿不到文件时，打开 DOI 页面自行下载。"
                    : "这篇文献没有 DOI。把 PDF 放进文献库后，这里才会显示原文。"}
                </p>
                {document.doi ? (
                  <a href={`https://doi.org/${document.doi}`} target="_blank" rel="noreferrer">{document.doi}</a>
                ) : null}
                {canEdit && document.doi ? (
                  <button
                    className="primary"
                    type="button"
                    onClick={() => {
                      api<DocumentRow>(`/api/documents/${documentId}/original`, { method: "POST" })
                        .then((updated) => setDocument(updated))
                        .catch((reason) => setError(messageOf(reason)));
                    }}
                  >
                    按 DOI 获取原文
                  </button>
                ) : null}
              </div>
            ) : (
              <iframe title="原文" src={frame} />
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function Understanding({
  document, canEdit, onPage, onUpdated, onError,
}: {
  document: DocumentRow;
  canEdit: boolean;
  onPage: (page: number) => void;
  onUpdated: (document: DocumentRow) => void;
  onError: (message: string) => void;
}) {
  const [pending, setPending] = useState(false);
  const [packId, setPackId] = useState<number | null>(null);
  const [notice, setNotice] = useState("");
  const items = document.understanding ?? [];
  const note = document.understanding_checked
    ? "正文里还对不上研究问题、方法、数据、结果或主张。"
    : "还没有从正文抽出可核对内容。抽不到的项目会留空，不会补写。";

  async function saveItem(item: UnderstandingItem) {
    let target = packId;
    if (!target) {
      const packs = await api<Pack[]>("/api/packs");
      target = packs[0]?.id ?? null;
    }
    if (!target) {
      const created = await api<Pack>("/api/packs", { method: "POST", body: JSON.stringify({ title: "报告材料", purpose: "" }) });
      target = created.id;
    }
    setPackId(target);
    await api(`/api/packs/${target}/items`, {
      method: "POST",
      body: JSON.stringify({
        document_id: document.id,
        kind: item.kind,
        section: UNDERSTANDING_LABELS[item.kind] || "摘录",
      }),
    });
    setNotice("已放入材料包。以后重新解析这篇文献，这条仍保持现在的文字。");
  }

  return (
    <section className="understanding">
      <p className="kicker">内容理解</p>
      {notice ? <p className="quiet">{notice}</p> : null}
      {items.length === 0 ? <p className="quiet">{note}</p> : null}
      {items.map((item) => (
        <article key={item.kind}>
          <b>{UNDERSTANDING_LABELS[item.kind] || item.kind}</b>
          <p>{item.text}</p>
          <button type="button" onClick={() => onPage(item.page)}>第 {item.page} 页</button>
          <small>{item.evidence}</small>
          <button className="ghost" type="button" onClick={() => saveItem(item).catch((reason) => onError(messageOf(reason)))}>放入材料包</button>
        </article>
      ))}
      {canEdit ? (
        <button
          className="ghost"
          type="button"
          disabled={pending}
          onClick={() => {
            setPending(true);
            api<DocumentRow>(`/api/documents/${document.id}/understand`, { method: "POST" })
              .then(onUpdated)
              .catch((reason) => onError(messageOf(reason)))
              .finally(() => setPending(false));
          }}
        >
          {pending ? "正在对照正文" : "从正文抽出"}
        </button>
      ) : null}
    </section>
  );
}

function Search({ initialQuery = "", onOpen }: { initialQuery?: string; onOpen: (id: number, page?: number) => void }) {
  const [session, setSession] = useState<{ id: string; published_at: string | null } | null>(null);
  const [query, setQuery] = useState(initialQuery);
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [terms, setTerms] = useState<string[]>([]);
  const [packId, setPackId] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    api<{ id: string; published_at: string | null }>("/api/search-sessions", { method: "POST" })
      .then(async (opened) => {
        setSession(opened);
        if (!initialQuery.trim()) return;
        const payload = await api<{ results: Hit[]; expanded_terms?: string[] }>(`/api/search-sessions/${opened.id}/query`, {
          method: "POST",
          body: JSON.stringify({ q: initialQuery, limit: 8 }),
        });
        setHits(payload.results);
        setTerms(payload.expanded_terms || []);
      })
      .catch((reason) => setError(messageOf(reason)));
    api<Pack[]>("/api/packs").then((rows) => {
      if (rows[0]) setPackId(rows[0].id);
    }).catch(() => undefined);
  }, []);

  async function run(event?: FormEvent) {
    event?.preventDefault();
    if (!session) return;
    const payload = await api<{ results: Hit[]; expanded_terms?: string[] }>(`/api/search-sessions/${session.id}/query`, {
      method: "POST",
      body: JSON.stringify({ q: query, limit: 8 }),
    });
    setHits(payload.results);
    setTerms(payload.expanded_terms || []);
  }

  return (
    <>
      {error ? <div className="error">{error}</div> : null}
      {notice ? <p className="quiet">{notice}</p> : null}
      <p className="quiet">这次检索使用 {formatTime(session?.published_at)} 的文献版本。发布新版本不会改写这次结果。</p>
      {terms.length ? <p className="quiet">中文已对应文献用语：{terms.join("、")}</p> : null}
      <form className="searchbox" onSubmit={(event) => run(event).catch((reason) => setError(messageOf(reason)))}>
        <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="输入术语、句子或你正在写的那一句" />
        <button className="primary" type="submit">检索</button>
        <button className="ghost" type="button" onClick={() => api<{ id: string; published_at: string | null }>("/api/search-sessions", { method: "POST" }).then((next) => { setSession(next); setHits(null); })}>改用最新版本</button>
      </form>
      {hits && hits.length === 0 ? <div className="empty"><strong>没有对应片段</strong>换一个说法，或确认这篇文献已经发布。</div> : null}
      <div className="hits">
        {hits?.map((hit) => (
          <article key={hit.chunk_id} className="hit">
            <button onClick={() => onOpen(hit.document_id, hit.page_start)}>
              <strong>{hit.title}</strong>
            </button>
            <div className="meta">{[hit.authors, hit.year].filter(Boolean).join(" · ")} · 第 {hit.page_start} 页</div>
            <p>{hit.excerpt}</p>
            <button className="ghost" onClick={() => {
              const save = async () => {
                let target = packId;
                if (!target) {
                  const created = await api<Pack>("/api/packs", { method: "POST", body: JSON.stringify({ title: "报告材料", purpose: "" }) });
                  target = created.id;
                  setPackId(created.id);
                }
                await api(`/api/packs/${target}/items`, { method: "POST", body: JSON.stringify({ chunk_id: hit.chunk_id, section: "摘录" }) });
                setNotice("已放入材料包。文献以后更新时，这条摘录仍保持现在的文字。");
              };
              save().catch((reason) => setError(messageOf(reason)));
            }}>放入材料包</button>
          </article>
        ))}
      </div>
    </>
  );
}

function Materials() {
  const [packs, setPacks] = useState<Pack[]>([]);
  const [current, setCurrent] = useState<Pack | null>(null);
  const [title, setTitle] = useState("报告材料");
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");

  function load() {
    api<Pack[]>("/api/packs").then(setPacks).catch((reason) => setError(messageOf(reason)));
  }

  useEffect(() => { load(); }, []);

  return (
    <>
      {error ? <div className="error">{error}</div> : null}
      <form className="composer" onSubmit={(event) => {
        event.preventDefault();
        api<Pack>("/api/packs", { method: "POST", body: JSON.stringify({ title, purpose: "用于整理报告引用" }) })
          .then((pack) => { setTitle("报告材料"); setCurrent(pack); load(); })
          .catch((reason) => setError(messageOf(reason)));
      }}>
        <input value={title} onChange={(event) => setTitle(event.target.value)} />
        <button className="primary" type="submit">新建材料包</button>
      </form>
      <div className="list pack-list">
        {packs.map((pack) => (
          <button key={pack.id} className="doc" onClick={() => { setDraft(""); api<Pack>(`/api/packs/${pack.id}`).then(setCurrent); }}>
            <strong>{pack.title}</strong>
            <span className="stamp published">私有</span>
            <em>{pack.purpose || "收集来的原文摘录"}</em>
          </button>
        ))}
      </div>
      {current?.items ? (
        <article className="answer pack-sheet">
          <p className="kicker">{current.title}</p>
          <p className="row">
            <a href={`/api/packs/${current.id}/export`}>导出摘录</a>
            <button className="primary" type="button" onClick={() => {
              fetch(`/api/packs/${current.id}/report`)
                .then(async (response) => {
                  if (!response.ok) throw new Error("报告草稿没有生成");
                  setDraft(await response.text());
                })
                .catch((reason) => setError(messageOf(reason)));
            }}>生成报告草稿</button>
          </p>
          {draft ? <pre>{draft}</pre> : null}
          {current.items.length === 0 ? <p className="quiet">还没有片段。可以在检索、问答或文献的内容理解里放入。</p> : null}
          {current.items.map((item) => (
            <div key={item.id} className="hit">
              <p className="kicker">{item.section || "摘录"}</p>
              <strong>{item.title}</strong>
              <div className="meta">{[item.authors, item.year].filter(Boolean).join(" · ")} · 第 {item.page_start} 页{item.in_current_version ? "" : " · 不在当前版本"}</div>
              <p>{item.excerpt}</p>
              {item.title_changed ? <p className="quiet">当前题名已改为：{item.current_title}</p> : null}
              <form key={`${item.id}-${item.section}-${item.note || ""}`} className="pack-edit" onSubmit={(event) => {
                event.preventDefault();
                const form = new FormData(event.currentTarget);
                api<Pack>(`/api/packs/${current.id}/items/${item.id}`, {
                  method: "PATCH",
                  body: JSON.stringify({
                    section: String(form.get("section") || ""),
                    note: String(form.get("note") || ""),
                  }),
                }).then(setCurrent).catch((reason) => setError(messageOf(reason)));
              }}>
                <label><span>章节</span><input name="section" defaultValue={item.section} /></label>
                <label><span>笔记</span><textarea name="note" defaultValue={item.note || ""} placeholder="只写给自己看，不会当成文献原文" /></label>
                <button className="ghost" type="submit">记下</button>
              </form>
            </div>
          ))}
        </article>
      ) : null}
    </>
  );
}

type SearchStep = {
  query: string;
  expanded_terms?: string[];
  hits: { title: string; page_start: number; document_id: number }[];
};
type AnswerPayload = {
  answer: string;
  insufficient: boolean;
  mode?: string;
  findings?: { claim: string; sources: { chunk_id: number; title: string; page_start: number; document_id: number }[] }[];
  citations: Hit[];
  expanded_terms?: string[];
  searches?: SearchStep[];
};
type ChatTurn = { id: number; question: string; answer?: AnswerPayload; error?: string };

const CHAT_SUGGESTIONS = [
  "这些材料如何描述方法和数据？",
  "有哪些结论能回到原文的某一页？",
];
const QUESTION_LIMIT = 2000;

function shownAnswer(answer: AnswerPayload) {
  const text = (answer.answer || "").trim();
  const lines = text.split("\n");
  if (lines[0]?.startsWith("已将中文问题对应为文献用语")) {
    return lines.slice(1).join("\n").trim();
  }
  return text;
}

function Ask({ initialQuestion = "", onOpen }: { initialQuestion?: string; onOpen: (id: number, page?: number) => void }) {
  const [session, setSession] = useState<{ id: string; published_at: string | null; mode?: string } | null>(null);
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const nextId = useRef(1);
  const composer = useRef<HTMLTextAreaElement>(null);
  const latest = useRef<HTMLElement>(null);
  const busy = useRef(false);
  const alive = useRef(true);

  async function submit(sessionId: string, text: string, replaceId?: number) {
    const trimmed = text.trim();
    if (!trimmed || busy.current) return;
    if (!/[\w\u4e00-\u9fff]/u.test(trimmed)) {
      setError("请写下要查的内容");
      return;
    }
    if (trimmed.length > QUESTION_LIMIT) {
      setError(`问题最多 ${QUESTION_LIMIT} 字`);
      return;
    }
    busy.current = true;
    setPending(true);
    setError("");
    const id = replaceId ?? nextId.current++;
    if (replaceId === undefined) {
      setTurns((current) => [...current, { id, question: trimmed }]);
      setQuestion("");
      if (composer.current) composer.current.style.height = "auto";
    } else {
      setTurns((current) => current.map((turn) => (turn.id === id ? { ...turn, error: undefined, answer: undefined } : turn)));
    }
    try {
      const payload = await api<AnswerPayload>(
        `/api/qa-sessions/${sessionId}/messages`,
        { method: "POST", body: JSON.stringify({ question: trimmed }) },
      );
      if (!alive.current) return;
      setTurns((current) => current.map((turn) => (turn.id === id ? { ...turn, answer: payload, error: undefined } : turn)));
    } catch (reason) {
      if (!alive.current) return;
      setTurns((current) => current.map((turn) => (turn.id === id ? { ...turn, error: messageOf(reason) } : turn)));
    } finally {
      busy.current = false;
      if (alive.current) setPending(false);
    }
  }

  useEffect(() => {
    let cancelled = false;
    api<{ id: string; published_at: string | null; mode?: string }>("/api/qa-sessions", { method: "POST" })
      .then((opened) => {
        if (cancelled) return;
        setSession(opened);
        if (initialQuestion.trim()) void submit(opened.id, initialQuestion);
      })
      .catch((reason) => { if (!cancelled) setError(messageOf(reason)); });
    return () => { cancelled = true; alive.current = false; };
    // The opening question belongs to this mounted conversation only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    latest.current?.scrollIntoView({ block: "start" });
  }, [turns.length, pending]);

  function onComposeKey(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (session) void submit(session.id, question);
    }
  }

  function grow(event: FormEvent<HTMLTextAreaElement>) {
    const node = event.currentTarget;
    node.style.height = "auto";
    node.style.height = `${Math.min(node.scrollHeight, 160)}px`;
  }

  const lead = session?.mode === "agent"
    ? "在当前文献版本里检索，再从命中片段里挖出能对上原文的知识点。"
    : session
      ? "当前没有配齐生成模型。回答只整理已发布原文的摘录，并给出页码。"
      : "正在准备对话。";
  const over = question.length > QUESTION_LIMIT;
  const hint = over
    ? `已超出 ${question.length - QUESTION_LIMIT} 字，请缩短后再发送`
    : error || "Enter 发送，Shift+Enter 换行";

  return (
    <section className="chat">
      <div className="chat-scroll">
        <div className="chat-stream">
          {turns.length === 0 ? (
            <div className="chat-empty">
              <h2>向这批文献提问</h2>
              <p>{lead} 文献版本：{formatTime(session?.published_at)}。</p>
              <div className="chat-suggestions">
                {CHAT_SUGGESTIONS.map((item) => (
                  <button key={item} type="button" disabled={!session || pending} onClick={() => session && void submit(session.id, item)}>
                    {item}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            turns.map((turn, index) => (
              <article key={turn.id} className="chat-turn" ref={index === turns.length - 1 ? latest : undefined}>
                <div className="user-row">
                  <p className="user-bubble">{turn.question}</p>
                </div>
                <div className="assistant-row">
                  <span className="assistant-mark" aria-hidden="true"><Mark /></span>
                  <div className="assistant-body">
                    {turn.error ? (
                      <div className="error chat-fail">
                        <span>{turn.error}</span>
                        <button type="button" disabled={pending || !session} onClick={() => session && void submit(session.id, turn.question, turn.id)}>重试</button>
                      </div>
                    ) : null}
                    {!turn.answer && !turn.error ? <p className="chat-wait" role="status"><i /><i /><i />正在检索文献</p> : null}
                    {turn.answer ? <AssistantMessage answer={turn.answer} onOpen={onOpen} onError={setError} /> : null}
                  </div>
                </div>
              </article>
            ))
          )}
        </div>
      </div>
      <form className="chat-composer" onSubmit={(event) => { event.preventDefault(); if (session) void submit(session.id, question); }}>
        <div className="chat-stream">
          <div className={`chat-box${over ? " is-over" : ""}`}>
            <textarea
              ref={composer}
              rows={1}
              value={question}
              placeholder={session ? "继续提问" : "正在准备对话"}
              disabled={!session}
              onChange={(event) => { setQuestion(event.target.value); if (error) setError(""); }}
              onInput={grow}
              onKeyDown={onComposeKey}
            />
            <button className="send" type="submit" disabled={!session || pending || over || !question.trim()} aria-label="发送">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V6M6 11l6-6 6 6" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
            </button>
          </div>
          <p className={`chat-hint${over || error ? " is-over" : ""}`}>{hint}</p>
        </div>
      </form>
    </section>
  );
}

function AssistantMessage({
  answer, onOpen, onError,
}: {
  answer: AnswerPayload;
  onOpen: (id: number, page?: number) => void;
  onError: (message: string) => void;
}) {
  const findings = answer.findings ?? [];
  const searches = answer.searches ?? [];
  const [packId, setPackId] = useState<number | null>(null);
  const [saved, setSaved] = useState<number[]>([]);
  const label = answer.insufficient ? "依据不足" : answer.mode === "agent" ? "挖出的知识点" : "原文摘录";

  async function saveChunk(chunkId: number, quote = "") {
    let target = packId;
    if (!target) {
      const packs = await api<Pack[]>("/api/packs");
      target = packs[0]?.id ?? null;
    }
    if (!target) {
      const created = await api<Pack>("/api/packs", { method: "POST", body: JSON.stringify({ title: "报告材料", purpose: "" }) });
      target = created.id;
    }
    setPackId(target);
    await api(`/api/packs/${target}/items`, {
      method: "POST",
      body: JSON.stringify({ chunk_id: chunkId, section: "问答", quote }),
    });
    setSaved((current) => current.includes(chunkId) ? current : [...current, chunkId]);
  }

  function saveButton(chunkId: number, quote = "") {
    const done = saved.includes(chunkId);
    return (
      <button className="ghost" type="button" disabled={done} onClick={() => saveChunk(chunkId, quote).catch((reason) => onError(messageOf(reason)))}>
        {done ? "已放入" : "放入材料包"}
      </button>
    );
  }

  return (
    <div className="assistant-card">
      <p className={`chat-status${answer.insufficient ? " is-weak" : ""}`}>{label}</p>
      {searches.length > 0 ? (
        <details className="search-fold">
          <summary>检索 {searches.length} 次{answer.expanded_terms?.length ? ` · ${answer.expanded_terms.join("、")}` : ""}</summary>
          <ol className="search-trace">
            {searches.map((step, index) => (
              <li key={`${step.query}-${index}`}>
                <span>{step.query}</span>
                <div>
                  {step.hits.map((hit, hitIndex) => (
                    <button key={`${hit.document_id}-${hit.page_start}-${hitIndex}`} type="button" onClick={() => onOpen(hit.document_id, hit.page_start)}>
                      {hit.title} · 第 {hit.page_start} 页
                    </button>
                  ))}
                </div>
              </li>
            ))}
          </ol>
        </details>
      ) : null}
      {findings.length > 0 ? (
        <ol className="findings">
          {findings.map((finding) => (
            <li key={`${finding.claim}-${finding.sources[0]?.chunk_id ?? 0}`}>
              <p>{finding.claim}</p>
              <div className="finding-sources">
                {finding.sources.map((source) => (
                  <div key={source.chunk_id} className="source-row">
                    <button type="button" onClick={() => onOpen(source.document_id, source.page_start)}>
                      {source.title} · 第 {source.page_start} 页
                    </button>
                    {saveButton(source.chunk_id)}
                  </div>
                ))}
              </div>
            </li>
          ))}
        </ol>
      ) : (
        <p className="chat-prose">{shownAnswer(answer)}</p>
      )}
      {answer.citations.length > 0 ? (
        <div className="chat-cites">
          {answer.citations.map((hit) => (
            <article key={hit.chunk_id}>
              <button type="button" onClick={() => onOpen(hit.document_id, hit.page_start)}>{hit.title}</button>
              <small>第 {hit.page_start} 页</small>
              <p>{hit.excerpt}</p>
              {saveButton(hit.chunk_id, hit.excerpt)}
            </article>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function Settings() {
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [email, setEmail] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [hint, setHint] = useState("");
  const [saved, setSaved] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    api<{
      llm_base_url: string;
      llm_model: string;
      contact_email: string;
      llm_api_key_hint: string;
    }>("/api/settings")
      .then((prefs) => {
        setBaseUrl(prefs.llm_base_url || "");
        setModel(prefs.llm_model || "");
        setEmail(prefs.contact_email || "");
        setHint(prefs.llm_api_key_hint || "");
      })
      .catch((reason) => setError(messageOf(reason)));
  }, []);

  async function save(event: FormEvent, clearKey = false) {
    event.preventDefault();
    setError("");
    setSaved("");
    const body: Record<string, string> = {
      llm_base_url: baseUrl.trim(),
      llm_model: model.trim(),
      contact_email: email.trim(),
    };
    if (clearKey) body.llm_api_key = "";
    else if (apiKey.trim()) body.llm_api_key = apiKey.trim();
    const prefs = await api<{ llm_api_key_hint: string }>("/api/settings", {
      method: "PUT",
      body: JSON.stringify(body),
    });
    setApiKey("");
    setHint(prefs.llm_api_key_hint || "");
    setSaved(clearKey ? "已清除本机保存的密钥" : "已保存在本机");
  }

  return (
    <section className="card settings-sheet">
      {error ? <div className="error">{error}</div> : null}
      <h3>生成模型</h3>
      <p className="lede">配齐接口、模型名和密钥后，问答会在当前文献版本里最多检索 4 次，再从命中片段挖掘知识点。密钥仍只留在本机。</p>
      <form onSubmit={(event) => save(event).catch((reason) => setError(messageOf(reason)))}>
        <label>
          <span>接口地址</span>
          <input value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} placeholder="https://api.openai.com/v1" />
        </label>
        <label>
          <span>模型名称</span>
          <input value={model} onChange={(event) => setModel(event.target.value)} placeholder="例如 gpt-4.1-mini" />
        </label>
        <label>
          <span>API Key</span>
          <input
            type="password"
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
            placeholder={hint || "留空则不修改"}
            autoComplete="off"
          />
        </label>
        {hint ? <p className="quiet">{hint}。完整密钥不会再次显示。</p> : null}
        <div className="row">
          <button className="primary" type="submit">保存设置</button>
          <button className="ghost" type="button" onClick={(event) => save(event, true).catch((reason) => setError(messageOf(reason)))}>清除密钥</button>
        </div>
        {saved ? <p className="quiet">{saved}</p> : null}
      </form>
      <h3>按 DOI 获取原文</h3>
      <p className="lede">本机没有 PDF 时，用文献上的 DOI 向开放获取来源要文件。查询需要一个邮箱，只用于这项请求，不发给模型。</p>
      <form onSubmit={(event) => save(event).catch((reason) => setError(messageOf(reason)))}>
        <label>
          <span>联系邮箱</span>
          <input value={email} onChange={(event) => setEmail(event.target.value)} placeholder="name@example.com" />
        </label>
        <button className="primary" type="submit">保存邮箱</button>
      </form>
    </section>
  );
}

function Admin({ authRequired, onChanged }: { authRequired: boolean; onChanged: () => void }) {
  const [note, setNote] = useState("");
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [form, setForm] = useState({ username: "", password: "", role: "editor" });
  const [error, setError] = useState("");

  function load() {
    api<Snapshot[]>("/api/snapshots").then(setSnapshots).catch((reason) => setError(messageOf(reason)));
    api<User[]>("/api/users").then(setUsers).catch(() => undefined);
    api<Job[]>("/api/jobs").then(setJobs).catch(() => undefined);
  }

  useEffect(() => { load(); }, []);
  useEffect(() => {
    const busy = jobs.some((job) => job.type === "reembed" && (job.status === "pending" || job.status === "running"));
    if (!busy) return;
    const timer = window.setInterval(load, 3000);
    return () => window.clearInterval(timer);
  }, [jobs]);

  async function publish() {
    const version = await api<Version>("/api/version");
    await api("/api/publish", { method: "POST", body: JSON.stringify({ base_snapshot_id: version.snapshot_id, note }) });
    setNote("");
    onChanged();
    load();
  }

  async function rebuild() {
    await api("/api/embeddings/rebuild", { method: "POST", body: JSON.stringify({ model: "BAAI/bge-m3" }) });
    onChanged();
    load();
  }

  async function rollback(snapshotId: number) {
    const version = await api<Version>("/api/version");
    await api("/api/rollback", {
      method: "POST",
      body: JSON.stringify({ snapshot_id: snapshotId, base_snapshot_id: version.snapshot_id }),
    });
    onChanged();
    load();
  }

  async function addUser(event: FormEvent) {
    event.preventDefault();
    await api("/api/users", { method: "POST", body: JSON.stringify(form) });
    setForm({ username: "", password: "", role: "editor" });
    load();
  }

  return (
    <div className="admin-grid">
      {error ? <div className="error" style={{ gridColumn: "1 / -1" }}>{error}</div> : null}
      <section className="card">
        <h3>发布</h3>
        <p className="quiet">发布生成一个新的文献版本。已经打开的检索和问答仍使用它们开始时的版本。</p>
        <label><span>备注</span><input value={note} onChange={(event) => setNote(event.target.value)} placeholder="例如：加入三篇新文献" /></label>
        <button className="primary" onClick={() => publish().catch((reason) => setError(messageOf(reason)))}>发布</button>
        <button className="ghost" onClick={() => rebuild().catch((reason) => setError(messageOf(reason)))}>换用 bge-m3 并发布</button>
        <div>
          {snapshots.map((item) => (
            <div className="snap" key={item.id}>
              <span>#{item.id} · {formatTime(item.created_at)} · {item.document_count} 篇{item.current ? " · 当前" : ""}{item.note ? ` · ${item.note}` : ""}</span>
              {item.current ? null : <button className="ghost" onClick={() => rollback(item.id).catch((reason) => setError(messageOf(reason)))}>回滚到这里</button>}
            </div>
          ))}
        </div>
      </section>
      {authRequired ? <section className="card">
        <h3>使用者</h3>
        <form onSubmit={(event) => addUser(event).catch((reason) => setError(messageOf(reason)))}>
          <label><span>账号</span><input value={form.username} onChange={(event) => setForm({ ...form, username: event.target.value })} /></label>
          <label><span>密码</span><input type="password" value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} /></label>
          <label>
            <span>角色</span>
            <select value={form.role} onChange={(event) => setForm({ ...form, role: event.target.value })}>
              <option value="editor">编辑</option>
              <option value="reader">读者</option>
              <option value="admin">管理员</option>
            </select>
          </label>
          <button className="primary" type="submit">添加</button>
        </form>
        <ul className="people">
          {users.map((item) => (
            <li key={item.id}>
              <span>{item.username} · {item.role === "admin" ? "管理员" : item.role === "editor" ? "编辑" : "读者"}{item.disabled ? " · 已停用" : ""}</span>
            </li>
          ))}
        </ul>
      </section> : null}
      <section className="card" style={{ gridColumn: "1 / -1" }}>
        <h3>最近任务</h3>
        {jobs.length === 0 ? <p className="quiet">还没有解析任务。</p> : jobs.slice(0, 8).map((job) => (
          <div className="snap" key={job.id}>
            <span>#{job.id} · {job.type === "reembed" ? "嵌入重建" : `文献 ${job.document_id}`} · {job.status}</span>
            <span className="quiet">{job.error}</span>
          </div>
        ))}
      </section>
    </div>
  );
}

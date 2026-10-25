"use client";

import { useState, useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { tokens, ask, canUsePanel, Me, Source, CollectionRef } from "@/lib/api";
import { requireAuth } from "@/lib/auth";
import styles from "./page.module.css";

interface Message {
  role: "user" | "assistant";
  content: string;
  sources?: Source[];
}

export default function ChatPage() {
  const router = useRouter();
  const [user, setUser] = useState<Me | null>(null);
  // Wybrane kolekcje; pusta lista = pytanie do wszystkich dostępnych
  const [selected, setSelected] = useState<string[]>(() => {
    if (typeof window === "undefined") return [];
    try { return JSON.parse(sessionStorage.getItem("chat_collections") || "[]"); } catch { return []; }
  });
  const [messages, setMessages] = useState<Message[]>(() => {
    if (typeof window === "undefined") return [];
    try {
      const saved = sessionStorage.getItem("chat_messages");
      if (!saved) return [];
      return JSON.parse(saved).filter((m: Message) => m.content.trim().length > 0);
    } catch { return []; }
  });
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const messagesEl = useRef<HTMLDivElement>(null);
  const textareaEl = useRef<HTMLTextAreaElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    setSending(false);
    if (abortRef.current) { abortRef.current.abort(); abortRef.current = null; }
    requireAuth(router).then(u => {
      setUser(u);
      // usuń z wyboru kolekcje, do których nie ma już dostępu
      if (u) setSelected(prev => prev.filter(id => u.collections.some(c => c.id === id)));
    });
  }, []);

  useEffect(() => {
    try { sessionStorage.setItem("chat_collections", JSON.stringify(selected)); } catch {}
  }, [selected]);

  useEffect(() => {
    if (messagesEl.current) {
      messagesEl.current.scrollTop = messagesEl.current.scrollHeight;
    }
    if (messages.length > 0) {
      try { sessionStorage.setItem("chat_messages", JSON.stringify(messages.filter(m => m.content.trim()))); }
      catch {}
    }
  }, [messages]);

  function clearChat() {
    setMessages([]);
    try { sessionStorage.removeItem("chat_messages"); } catch {}
  }

  function renderContent(text: string) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return <>{parts.map((part, i) =>
    part.startsWith("**") && part.endsWith("**")
      ? <strong key={i}>{part.slice(2, -2)}</strong>
      : <span key={i} style={{whiteSpace:"pre-wrap"}}>{part}</span>
  )}</>;
}

  function handleLogout() {
    if (!window.confirm("Wylogować się?")) return;
    tokens.clear();
    try { sessionStorage.removeItem("chat_messages"); } catch {}
    router.replace("/login");
  }

  function autoResize(el: HTMLTextAreaElement) {
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 120) + "px";
  }

  function onKey(e: React.KeyboardEvent) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
  }

  function stop() {
    if (abortRef.current) { abortRef.current.abort(); abortRef.current = null; }
    setTimeout(() => {
      setSending(false);
      setMessages(prev => {
        const u = [...prev];
        const last = u[u.length-1];
        if (last?.role === "assistant" && !last.content) {
          u[u.length-1] = { ...last, content: "Zatrzymano.", sources: [] };
        }
        return u;
      });
    }, 50);
  }

  async function send() {
    const q = question.trim();
    if (!q || sending) return;

    setMessages(prev => [...prev, { role: "user", content: q }, { role: "assistant", content: "" }]);
    setQuestion("");
    if (textareaEl.current) textareaEl.current.style.height = "auto";
    if (abortRef.current) abortRef.current.abort();
    abortRef.current = new AbortController();
    setSending(true);

    let answer = "";
    let sources: Source[] | null = null;
    const update = () => setMessages(prev => {
      const u = [...prev];
      u[u.length - 1] = { role: "assistant", content: answer, sources: sources ?? undefined };
      return u;
    });

    try {
      await ask(q, selected.length ? selected : null, {
        onSources(s) { sources = s; update(); },
        onToken(t) { answer += t.replace(/([^\n])(- )/g, "$1\n- "); update(); },
      }, abortRef.current.signal);
    } catch (e: any) {
      if (e?.name !== "AbortError") {
        answer = answer ? `${answer}\n\n[${e?.message || "Błąd serwera"}]` : (e?.message || "Błąd połączenia z serwerem.");
      }
    }

    setSending(false);
    setMessages(prev => {
      const u = [...prev];
      u[u.length - 1] = { role: "assistant", content: answer, sources: sources ?? [] };
      return u;
    });
  }

  if (!user) return null;

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <h1 className={styles.logo}>firmowyGPT</h1>
        <div className={styles.headerActions}>
          <button className={styles.headerBtn} onClick={clearChat}>Wyczyść rozmowę</button>
          <span className={styles.who} title={user.is_admin ? "administrator" : undefined}>
            {user.email}{user.is_admin ? " · admin" : ""}
          </span>
          {canUsePanel(user) && (
            <a href="/admin" className={styles.headerLink}>Panel</a>
          )}
          <button className={styles.headerBtn} onClick={handleLogout}>Wyloguj</button>
        </div>
      </header>

      <div className={styles.messages} ref={messagesEl}>
        {messages.length === 0 && (
          <div className={styles.empty} style={{flexDirection:"column",gap:8}}>
            <span>{user.collections.length
              ? "Zadaj pytanie dotyczące dokumentów firmy."
              : "Nie masz jeszcze dostępu do żadnej kolekcji. Poproś administratora o dostęp."}</span>
            <span style={{fontSize:12,color:"#ccc"}}>Pierwsze zapytanie może potrwać chwilę dłużej.</span>
          </div>
        )}
        {messages.map((msg, i) => (
          <div key={i} className={`${styles.msgRow} ${styles[msg.role]}`}>
            <div className={`${styles.avatar} ${styles[msg.role]}`}>
              {msg.role === "user" ? "Ty" : "AI"}
            </div>
            <div className={
              msg.role === "assistant"
                ? (msg.sources && msg.sources.length > 0 && !msg.content?.startsWith("Nie znalazłem")
                    ? styles.assistantBubbleFixed 
                    : styles.assistantBubbleFit)
                : styles.bubble
            }>
              {!msg.content && !(msg.sources && msg.sources.length > 0) && sending && i === messages.length - 1 && (
                <div style={{display:"inline-flex",alignItems:"center",gap:8}}>
                  <span style={{color:"#bbb",fontSize:15,display:"inline-flex",alignItems:"center",gap:8}}>
                    Szukam w dokumentach <StatusDots />
                  </span>
                </div>
              )}
              {msg.content && renderContent(msg.content)}
              {msg.content && msg.sources && msg.sources.length > 0 && !msg.content.startsWith("Nie znalazłem") && (
                <hr style={{border:"none",borderTop:"0.5px solid var(--border,#e5e5e5)",margin:"8px 0"}} />
              )}
              {msg.sources && msg.sources.length > 0 && !msg.content?.startsWith("Nie znalazłem") && (
                <Sources sources={msg.sources} generating={sending && i === messages.length - 1 && !msg.content} />
              )}
            </div>
          </div>
        ))}
      </div>

      <div className={styles.inputArea}>
        <CollectionPicker collections={user.collections} selected={selected} onChange={setSelected} disabled={sending} />
        <div className={styles.inputBox}>
          <textarea
            ref={textareaEl}
            className={styles.textarea}
            placeholder="Zadaj pytanie..."
            rows={1}
            value={question}
            onChange={e => { setQuestion(e.target.value); autoResize(e.target); }}
            onKeyDown={onKey}
          />
          {sending
            ? <button className={styles.stopBtn} onClick={stop}>■</button>
            : <button className={styles.sendBtn} onClick={send} disabled={!question.trim()}>↑</button>
          }
        </div>
      </div>
    </div>
  );
}

function CollectionPicker({ collections, selected, onChange, disabled }: {
  collections: CollectionRef[];
  selected: string[];
  onChange: (ids: string[]) => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  if (collections.length < 2) return null;
  const label = selected.length === 0
    ? "Wszystkie kolekcje"
    : selected.length === 1
      ? collections.find(c => c.id === selected[0])?.name ?? "1 kolekcja"
      : `${selected.length} kolekcje`;
  const toggle = (id: string) =>
    onChange(selected.includes(id) ? selected.filter(x => x !== id) : [...selected, id]);

  return (
    <div className={styles.picker} ref={ref}>
      <button type="button" className={styles.pickerBtn} onClick={() => setOpen(o => !o)} disabled={disabled}
        title="W których kolekcjach szukać">
        {label} <span style={{ fontSize: 9 }}>▲</span>
      </button>
      {open && (
        <div className={styles.pickerMenu}>
          <label className={styles.pickerItem}>
            <input type="checkbox" checked={selected.length === 0} onChange={() => onChange([])} />
            Wszystkie kolekcje
          </label>
          <div className={styles.pickerSep} />
          {collections.map(c => (
            <label key={c.id} className={styles.pickerItem}>
              <input type="checkbox" checked={selected.includes(c.id)} onChange={() => toggle(c.id)} />
              {c.name}
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

function StatusDots() {
  return (
    <span style={{ display: "inline-flex", gap: 4, alignItems: "center" }}>
      {[0, 1, 2].map(i => (
        <span key={i} style={{
          width: 5, height: 5, borderRadius: "50%", background: "#ccc", display: "inline-block",
          animation: "bounce 1.2s ease-in-out infinite", animationDelay: `${i * 0.15}s`
        }} />
      ))}
    </span>
  );
}

function renderExcerpt(text: string) {
  const lines = text.split("\n");
  const result: React.ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i].trim();
    if (!line) { i++; continue; }

    // Tabela markdown
    if (line.startsWith("|") && line.endsWith("|")) {
      const tableLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        const l = lines[i].trim();
        if (!l.replace(/[\s|:-]/g, "")) { i++; continue; }
        tableLines.push(l);
        i++;
      }
      const rows = tableLines.map(l => l.split("|").filter(c => c !== "").map(c => c.trim()));
      result.push(
        <table key={`t${i}`} style={{width:"100%",borderCollapse:"collapse",fontSize:11,marginBottom:6}}>
          {rows.map((row, ri) => (
            <tr key={ri}>
              {row.map((cell, ci) => ri === 0
                ? <th key={ci} style={{textAlign:"left",padding:"3px 6px",borderBottom:"1px solid #eee",fontWeight:500,color:"#888"}}>{cell}</th>
                : <td key={ci} style={{padding:"3px 6px",borderBottom:"0.5px solid #f0f0f0",color:"#999"}}>{cell}</td>
              )}
            </tr>
          ))}
        </table>
      );
      continue;
    }

    // Numerowana lista
    const numMatch = line.match(/^(\d+)\.\s+(.+)/);
    if (numMatch) {
      result.push(
        <div key={i} style={{display:"flex",gap:6,marginBottom:2}}>
          <span style={{color:"#ccc",minWidth:16,textAlign:"right",flexShrink:0}}>{numMatch[1]}.</span>
          <span>{renderInline(numMatch[2])}</span>
        </div>
      );
      i++; continue;
    }

    // Bullet
    const bulletMatch = line.match(/^[-•*]\s+(.+)/);
    if (bulletMatch) {
      result.push(
        <div key={i} style={{display:"flex",gap:6,marginBottom:2}}>
          <span style={{color:"#ccc",flexShrink:0}}>·</span>
          <span>{renderInline(bulletMatch[1])}</span>
        </div>
      );
      i++; continue;
    }

    // Nagłówek sekcji (krótka linia zakończona ":")
    if (line.endsWith(":") && line.length < 60 && !line.includes("|")) {
      result.push(
        <p key={i} style={{margin:"8px 0 2px",fontWeight:500,color:"#888",fontSize:11}}>{line}</p>
      );
      i++; continue;
    }

    // Zwykły tekst
    result.push(
      <p key={i} style={{margin:"2px 0"}}>{renderInline(line)}</p>
    );
    i++;
  }
  return result;
}

function renderInline(text: string): React.ReactNode {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return <>{parts.map((p, k) =>
    p.startsWith("**") && p.endsWith("**")
      ? <strong key={k} style={{color:"#888"}}>{p.slice(2,-2)}</strong>
      : <span key={k}>{p}</span>
  )}</>;
}

function Sources({ sources, generating }: { sources: Source[], generating?: boolean }) {
  const [activeIdx, setActiveIdx] = useState<number|null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const seen = new Set<string>();
  const unique = sources.filter(s => {
    const key = `${s.source_file}__${s.page_num}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });

  function handleClick(i: number) {
    if (!unique[i]?.excerpt) return;
    const next = activeIdx === i ? null : i;
    setActiveIdx(next);
    if (next !== null) {
      setTimeout(() => {
        const el = ref.current?.querySelector(`[data-idx="${i}"]`);
        el?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }, 50);
    }
  }

  return (
    <div className={styles.sources} ref={ref}>
      {generating && (
        <div style={{color:"#bbb",fontSize:15,marginBottom:10,display:"flex",alignItems:"center",gap:8}}>
          <span>Generuję odpowiedź</span>
          <StatusDots />
        </div>
      )}
      {!generating && (
        <div className={styles.sourcesLabel} style={{marginBottom:6}}>
          {`Źródła (${unique.length})`}
        </div>
      )}
      <div style={{display:"flex",flexDirection:"column",gap:4}}>
        {unique.map((s, i) => {
          const page = s.page_num && s.page_num > 0 ? `, str. ${s.page_num}` : "";
          const name = s.source_file.replace(/\.[^.]+$/, "");
          const isActive = activeIdx === i;
          return (
            <div
              key={i}
              data-idx={i}
              onClick={() => handleClick(i)}
              style={{
                padding:"8px 10px", borderRadius:6,
                cursor: s.excerpt ? "pointer" : "default",
                border:"0.5px solid #eee",
                background: isActive ? "#fafafa" : "#fafafa"
              }}
            >
              <div style={{display:"flex",alignItems:"center",gap:6}}>
                <span style={{fontSize:11,fontWeight:500,color:"#ccc",background:"#f5f5f5",border:"0.5px solid #eee",borderRadius:4,padding:"1px 5px"}}>{i+1}</span>
                <span style={{fontSize:12,fontWeight:500,color:"#888"}}>{name}</span>
                <span style={{fontSize:11,color:"#bbb"}}>{page}</span>
                {s.excerpt && <span style={{fontSize:11,color:"#ccc",marginLeft:"auto"}}>{isActive?"zwiń ▲":"czytaj ▼"}</span>}
              </div>
              {isActive && s.excerpt && (
                <div style={{fontSize:12,color:"#999",lineHeight:1.8,marginTop:8,paddingTop:8,borderTop:"0.5px solid #eee",wordBreak:"break-word",overflowWrap:"break-word"}}>
                  {renderExcerpt(s.excerpt)}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
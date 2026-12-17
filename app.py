"""Local NotebookLM-style app: local storage + local embeddings, cloud LLM.

Papers arrive via the web UI or by dropping PDFs into the `inbox/` folder. Each paper is
identified (DOI -> Crossref, with an LLM fallback), renamed to Author_Year_Type.pdf,
indexed for search and stored in data/files.
"""
import asyncio
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from providers import answer as checked_answer
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote

import httpx
import sys
import subprocess
from contextlib import closing
from retrieval import Search, migrate
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from typing import Literal

load_dotenv()

BASE = Path(__file__).parent
WORKSPACE = Path(os.environ.get("LOCAL_NOTEBOOK_WORKSPACE", BASE))
WORKSPACE.mkdir(parents=True, exist_ok=True)
DATA = WORKSPACE / "data"
DATA.mkdir(exist_ok=True)
FILES = DATA / "files"  # renamed original files (PDFs) live here, one flat folder
FILES.mkdir(exist_ok=True)
INBOX = WORKSPACE / "inbox"  # drop folder: PDFs put here are indexed automatically
for _p in (INBOX, INBOX / "_failed", INBOX / "_duplicates"):
    _p.mkdir(exist_ok=True)
DB_PATH = DATA / "notebook.db"

# Models are normally set up in the browser (gear icon) and saved in data/settings.json. LLM_MODEL / LLM_MODELS in .env
# still work (useful for servers and scripted installs) and appear as an "environment" connection.
ENV_MODELS = list(dict.fromkeys([m for m in ([os.getenv("LLM_MODEL", "").strip()] +
                                             [m.strip() for m in os.getenv("LLM_MODELS", "").split(",")]) if m]))
APP_NAME = os.getenv("APP_NAME", "Local Notebook").strip() or "Local Notebook"
EMBED_MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
TOP_K = int(os.getenv("TOP_K", "8"))
MAX_TOKENS = int(os.getenv("MAX_TOKENS", "2500"))
DEFAULT_NOTEBOOK = os.getenv("DEFAULT_NOTEBOOK", "Library")
CROSSREF_MAILTO = os.getenv("CROSSREF_MAILTO", "").strip()
INBOX_SCAN_SECONDS = int(os.getenv("INBOX_SCAN_SECONDS", "5"))
INBOX_WORKERS = max(1, int(os.getenv("INBOX_WORKERS", "3")))  # papers prepared in parallel
EXTS = {".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".txt", ".md", ".html", ".htm"}


# ---------------------------------------------------------------- database
def db():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_db():
    con = db()
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS notebooks (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL,
            created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS sources (
            id INTEGER PRIMARY KEY,
            notebook_id INTEGER NOT NULL REFERENCES notebooks(id) ON DELETE CASCADE,
            name TEXT NOT NULL, text TEXT NOT NULL, n_chunks INTEGER DEFAULT 0,
            created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS chunks (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
            notebook_id INTEGER NOT NULL,
            page INTEGER, text TEXT NOT NULL, embedding BLOB NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_chunks_nb ON chunks(notebook_id);
        """
    )
    # migrations for databases created by earlier versions
    cols = {r["name"] for r in con.execute("PRAGMA table_info(sources)")}
    for col, ddl in {"file": "TEXT", "meta": "TEXT", "meta_status": "TEXT", "sha256": "TEXT", "doi": "TEXT"}.items():
        if col not in cols:
            con.execute(f"ALTER TABLE sources ADD COLUMN {col} {ddl}")
    con.commit()
    migrate(con)
    con.close()


init_db()


def source_path(sid, file=None):
    """Where the stored original of a source lives (old sources used <id>.pdf)."""
    if file is None:
        con = db()
        r = con.execute("SELECT file FROM sources WHERE id=?", (sid,)).fetchone()
        con.close()
        file = r["file"] if r else None
    return FILES / (file or f"{sid}.pdf")


# ---------------------------------------------------------------- embeddings
_embedder = None
_embed_lock = threading.Lock()


def embed(texts):
    import numpy as np
    global _embedder
    with _embed_lock:
        if _embedder is None:
            from fastembed import TextEmbedding

            _embedder = TextEmbedding(model_name=EMBED_MODEL, cache_dir=str(DATA / "models"),
                                      threads=min(2, os.cpu_count() or 2))
        vecs = np.array(list(_embedder.embed(texts, batch_size=64)), dtype=np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9
    return vecs


# ---------------------------------------------------------------- text extraction
try:  # PyMuPDF is several times faster than pypdf and handles two-column papers better
    import pymupdf
except ImportError:
    try:
        import fitz as pymupdf
    except ImportError:
        pymupdf = None


def _line_key(line):
    return re.sub(r"\d+", "#", line.strip())


def strip_running_lines(pages):
    """Remove journal headers / footers that repeat on most pages (they pollute search results)."""
    n = len(pages)
    if n < 5:
        return pages
    count = {}
    for _, t in pages:
        for k in {_line_key(x) for x in t.splitlines() if 8 <= len(x.strip()) <= 120}:
            count[k] = count.get(k, 0) + 1
    common = {k for k, c in count.items() if c >= max(3, 0.4 * n)}
    if not common:
        return pages
    return [(pg, "\n".join(x for x in t.splitlines() if _line_key(x) not in common)) for pg, t in pages]


REF_HEAD = re.compile(r"^\s*(?:\d+\.?\s*)?(?:references|bibliography|literature cited|reference list)\s*:?\s*$",
                      re.I | re.M)


def drop_references(pages):
    """Cut the reference list (usually 15-25% of a paper, useless for search and costly to embed)."""
    total = sum(len(t) for _, t in pages)
    cut, acc = None, 0
    for i, (_, t) in enumerate(pages):
        for m in REF_HEAD.finditer(t):
            if acc + m.start() > 0.5 * total:  # only a heading in the second half counts
                cut = (i, m.start())
        acc += len(t)
    if not cut:
        return pages
    i, pos = cut
    return pages[:i] + [(pages[i][0], pages[i][1][:pos])]


def extract_pages(name, raw):
    """Return list of (page_number_or_None, text)."""
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        if pymupdf is not None:
            with pymupdf.open(stream=raw, filetype="pdf") as doc:
                if doc.needs_pass:
                    raise ValueError("The PDF is password protected.")
                pages = [(i + 1, p.get_text()) for i, p in enumerate(doc)]
        else:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw))
            pages = [(i + 1, p.extract_text() or "") for i, p in enumerate(reader.pages)]
        return drop_references(strip_running_lines(pages))
    if ext == ".docx":
        import docx

        d = docx.Document(io.BytesIO(raw))
        text = "\n".join(p.text for p in d.paragraphs)
        for t in d.tables:
            text += "\n\n" + "\n".join(" | ".join(c.text.strip() for c in row.cells) for row in t.rows)
        return [(None, text)]
    if ext == ".pptx":
        from pptx import Presentation

        out = []
        for i, slide in enumerate(Presentation(io.BytesIO(raw)).slides):
            parts = []
            for sh in slide.shapes:
                if sh.has_text_frame:
                    parts.append(sh.text_frame.text)
                if getattr(sh, "has_table", False) and sh.has_table:
                    parts += [" | ".join(c.text for c in r.cells) for r in sh.table.rows]
            if slide.has_notes_slide:
                parts.append("Notes: " + slide.notes_slide.notes_text_frame.text)
            out.append((i + 1, "\n".join(x for x in parts if x.strip())))
        return out
    if ext == ".xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        out = []
        for i, ws in enumerate(wb.worksheets):
            rows = []
            for n, r in enumerate(ws.iter_rows(values_only=True)):
                if n >= 50_000:  # very long sheets: index the first 50,000 rows
                    break
                rows.append(r)
            out.append((i + 1, _table_blocks(ws.title, rows)))
        return out
    if ext == ".csv":
        import csv

        text = _decode(raw)
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        return [(None, _table_blocks(Path(name).stem, list(csv.reader(io.StringIO(text), dialect))[:50_000]))]
    if ext in (".html", ".htm"):
        return [(None, _html_text(_decode(raw)))]
    return [(None, _decode(raw))]


def _decode(raw):
    for enc in ("utf-8-sig", "cp1250", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def _html_text(html):
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.out, self.skip = [], 0

        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style", "noscript"):
                self.skip += 1
            elif tag in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "table", "section"):
                self.out.append("\n")

        def handle_endtag(self, tag):
            if tag in ("script", "style", "noscript") and self.skip:
                self.skip -= 1
            elif tag in ("p", "div", "h1", "h2", "h3", "h4", "table", "section"):
                self.out.append("\n\n")

        def handle_data(self, data):
            if not self.skip:
                self.out.append(data)

    p = P()
    p.feed(html)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", "".join(p.out))).strip()


def _table_blocks(name, rows, size=900):
    """Turn spreadsheet rows into text blocks; every block repeats the sheet name and header so a chunk is self-explanatory."""
    lines = [" | ".join("" if c is None else str(c).strip() for c in r) for r in rows]
    lines = [l for l in lines if l.strip(" |")]
    if not lines:
        return ""
    prefix = f"[{name}] columns: {lines[0]}"
    blocks, cur, n = [], [], 0
    for l in lines[1:]:
        if cur and n + len(l) > size:
            blocks.append(prefix + "\n" + "\n".join(cur))
            cur, n = [], 0
        cur.append(l)
        n += len(l) + 1
    if cur or not blocks:
        blocks.append(prefix + ("\n" + "\n".join(cur) if cur else ""))
    return "\n\n".join(blocks)


def chunk_text(text, size=1000, overlap=150):
    paras = [p.strip() for p in text.replace("\r", "").split("\n\n") if p.strip()]
    pieces = []
    for p in paras:  # hard-split very long paragraphs
        while len(p) > size:
            pieces.append(p[:size])
            p = p[size - overlap:]
        pieces.append(p)
    chunks, cur = [], ""
    for p in pieces:
        if cur and len(cur) + len(p) + 2 > size:
            chunks.append(cur)
            cur = cur[-overlap:] + "\n\n" + p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur.strip():
        chunks.append(cur)
    return chunks


# ---------------------------------------------------------------- LLM connections (set up in the browser)
SETTINGS_PATH = DATA / "settings.json"
_settings_lock = threading.Lock()
PROVIDERS = {  # litellm prefix, whether a key is needed, default address for local servers, where to get a key
    "anthropic": {"label": "Anthropic (Claude)", "prefix": "anthropic/", "key": True, "base_url": "",
                  "key_url": "https://console.anthropic.com/settings/keys"},
    "groq": {"label": "Groq (cloud)", "prefix": "groq/", "key": True, "base_url": "", "key_url": "https://console.groq.com/keys"},
    "gemini": {"label": "Google Gemini", "prefix": "gemini/", "key": True, "base_url": "",
               "key_url": "https://aistudio.google.com/apikey"},
    "openai": {"label": "OpenAI", "prefix": "openai/", "key": True, "base_url": "",
               "key_url": "https://platform.openai.com/api-keys"},
    "openrouter": {"label": "OpenRouter (many models)", "prefix": "openrouter/", "key": True, "base_url": "",
                   "key_url": "https://openrouter.ai/keys"},
    "ollama": {"label": "Ollama (runs on your computer)", "prefix": "ollama_chat/", "key": False,
               "base_url": "http://localhost:11434", "key_url": ""},
    "custom": {"label": "Other local server (LM Studio, llama.cpp, vLLM, ...)", "prefix": "openai/", "key": False,
               "base_url": "http://localhost:1234/v1", "key_url": ""},
}
LOCAL = {"ollama", "custom"}
CLOUD_CONTEXT_CHARS, LOCAL_CONTEXT_CHARS = 60_000, 12_000  # how much text one summary call may contain


def load_settings():
    try:
        d = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        return d if isinstance(d.get("connections"), list) else {"connections": []}
    except Exception:
        return {"connections": []}


def save_settings(d):
    with _settings_lock:
        tmp = SETTINGS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)  # the file holds API keys
        except OSError:
            pass
        tmp.replace(SETTINGS_PATH)


def all_models():
    """Every model the user can pick: [{id, label, provider, conn_id, model}]."""
    out = []
    for c in load_settings()["connections"]:
        for m in c.get("models", []):
            out.append({"id": f"{c['id']}::{m}", "label": m, "provider": c["provider"], "conn_id": c["id"], "model": m})
    for m in ENV_MODELS:
        out.append({"id": f"env::{m}", "label": m, "provider": "env", "conn_id": "env", "model": m})
    return out


def model_info(model_id):
    """Resolve a picker id to (litellm model name, extra kwargs, is_local)."""
    models = all_models()
    if not models:
        raise HTTPException(400, "No AI model is set up yet. Click the gear icon and connect a model.")
    if not model_id:
        model_id = models[0]["id"]
    m = next((x for x in models if x["id"] == model_id), None)
    if not m:
        raise HTTPException(400, "That model is no longer available. Pick another one in the chat box.")
    if m["conn_id"] == "env":  # .env: litellm reads the provider key from the environment itself
        return m["model"], {}, False
    c = next(c for c in load_settings()["connections"] if c["id"] == m["conn_id"])
    return conn_call(c["provider"], c.get("api_key"), c.get("base_url"), m["model"])


def conn_call(provider, api_key, base_url, model):
    spec = PROVIDERS[provider]
    kw = {}
    if api_key:
        kw["api_key"] = api_key
    elif provider == "custom":
        kw["api_key"] = "not-needed"  # local servers ignore it, but the client library requires a value
    base = (base_url or spec["base_url"]).strip().rstrip("/")
    if base and provider in LOCAL:
        kw["api_base"] = base
    if provider == "ollama":
        kw["num_ctx"] = 8192  # Ollama's default window (2-4k tokens) would silently cut off the excerpts
    return spec["prefix"] + model, kw, provider in LOCAL


def llm(messages, max_tokens=None, model=None, info=None):
    name, kw, _ = info or model_info(model)
    try:
        if os.getenv("NOTEBOOK_DESKTOP") == "1":
            from providers import complete
            return complete(name, kw, messages, max_tokens or MAX_TOKENS)
        import litellm
        litellm.drop_params = True
        r = litellm.completion(model=name, messages=messages, max_tokens=max_tokens or MAX_TOKENS, **kw)
        return checked_answer(r.model_dump() if hasattr(r, 'model_dump') else dict(r), "litellm")
    except Exception as e:  # surface provider errors (bad key, wrong model name...)
        raise HTTPException(502, f"The AI model returned an error: {e}")



def fetch_models(provider, api_key, base_url):
    """Ask the provider which models this key can use."""
    spec = PROVIDERS[provider]
    base = (base_url or spec["base_url"]).strip().rstrip("/")
    hdr, params = {}, {}
    if provider == "anthropic":
        url, hdr, params = "https://api.anthropic.com/v1/models", {"x-api-key": api_key or "", "anthropic-version": "2023-06-01"}, {"limit": 1000}
    elif provider == "gemini":
        url, params = "https://generativelanguage.googleapis.com/v1beta/models", {"key": api_key or "", "pageSize": 1000}
    elif provider == "openai":
        url, hdr = "https://api.openai.com/v1/models", {"Authorization": f"Bearer {api_key or ''}"}
    elif provider == "groq":
        url, hdr = "https://api.groq.com/openai/v1/models", {"Authorization": f"Bearer {api_key}"}
    elif provider == "openrouter":
        url = "https://openrouter.ai/api/v1/models"
    elif provider == "ollama":
        url = base + "/api/tags"
    else:
        url, hdr = base + "/models", ({"Authorization": f"Bearer {api_key}"} if api_key else {})
    try:
        r = httpx.get(url, headers=hdr, params=params, timeout=20)
    except Exception as e:
        raise ValueError(f"Could not reach {url.split('?')[0]}: {e}")
    if r.status_code in (401, 403):
        raise ValueError("The provider rejected the API key. Check that it is correct and active.")
    if r.status_code != 200:
        raise ValueError(f"The provider answered HTTP {r.status_code}: {r.text[:200]}")
    j = r.json()
    if provider == "gemini":
        ids = [m["name"].removeprefix("models/") for m in j.get("models", [])
               if "generateContent" in m.get("supportedGenerationMethods", [])]
    elif provider == "ollama":
        ids = [m["name"] for m in j.get("models", [])]
    else:
        ids = [m["id"] for m in j.get("data", [])]
    return sorted(set(ids))


# ---------------------------------------------------------------- bibliographic metadata
CROSSREF = "https://api.crossref.org/works"
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>,;]+")
TYPE_MAP = {
    "journal-article": "Article", "proceedings-article": "Conference", "book-chapter": "Chapter",
    "book": "Book", "monograph": "Book", "edited-book": "Book", "posted-content": "Preprint",
    "dissertation": "Thesis", "report": "Report", "reference-entry": "Entry", "standard": "Standard",
}


def _norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", s)


def title_in_text(title, text):
    """True if most words of `title` occur in `text` (guards against grabbing a cited paper's DOI)."""
    words = [w for w in _norm(title).split() if len(w) > 2]
    if not words:
        return False
    hay = set(_norm(text).split())
    return sum(w in hay for w in words) / len(words) >= 0.6


def doi_candidates(text):
    seen = []
    for m in DOI_RE.findall(text):
        d = m.rstrip(".)]}”")
        if d.lower() not in [s.lower() for s in seen]:
            seen.append(d)
    return seen[:4]


def _cr_get(url, params=None):
    headers = {"User-Agent": "LocalNotebook/0.2" + (f" (mailto:{CROSSREF_MAILTO})" if CROSSREF_MAILTO else "")}
    try:
        r = httpx.get(url, params=params, headers=headers, timeout=20)
        return r.json().get("message") if r.status_code == 200 else None
    except Exception:
        return None


def parse_cr(m):
    authors = [{"given": a.get("given", ""), "family": a.get("family") or a.get("name", "")} for a in m.get("author", [])]
    year = None
    for k in ("issued", "published-print", "published-online", "published"):
        dp = (m.get(k) or {}).get("date-parts") or [[None]]
        if dp and dp[0] and dp[0][0]:
            year = dp[0][0]
            break
    title = re.sub(r"<[^>]+>", "", (m.get("title") or [""])[0]).strip()
    return {
        "title": title, "authors": authors, "year": year,
        "journal": re.sub(r"<[^>]+>", "", (m.get("container-title") or [""])[0]),
        "volume": m.get("volume"), "issue": m.get("issue"), "pages": m.get("page"),
        "doi": m.get("DOI"), "cr_type": m.get("type"), "publisher": m.get("publisher"),
    }


def llm_metadata(text):
    """Ask the cloud LLM to read title/authors/year from the first pages (fallback when no DOI)."""
    model = load_settings().get("import_model")
    if not model or not text.strip():
        return None
    prompt = (
        "Extract bibliographic metadata of the document from the text of its first pages. "
        'Return ONLY JSON: {"title": str, "authors": ["Given Family", ...], "year": int or null, '
        '"journal": str or null, "doi": str or null}. Use null when unknown; do not guess.\n\n' + text[:3500]
    )
    try:
        out = llm([{"role": "user", "content": prompt}], max_tokens=400, model=model)
        j = json.loads(out[out.index("{"): out.rindex("}") + 1])
    except Exception:
        return None
    authors = []
    for a in j.get("authors") or []:
        a = str(a).strip()
        if not a:
            continue
        if "," in a:
            fam, giv = [x.strip() for x in a.split(",", 1)]
        else:
            parts = a.split()
            fam, giv = parts[-1], " ".join(parts[:-1])
        authors.append({"given": giv, "family": fam})
    try:
        year = int(j.get("year"))
    except (TypeError, ValueError):
        year = None
    return {"title": j.get("title") or "", "authors": authors, "year": year, "journal": j.get("journal") or "",
            "doi": j.get("doi") or None}


def get_metadata(filename, pages):
    """Return (meta dict, status). status: ok = matched in Crossref, review = best guess, none = unknown."""
    if Path(filename).suffix.lower() != ".pdf":
        return {}, "none"
    head = "\n".join(t for _, t in pages[:2])
    for doi in doi_candidates(head):
        m = _cr_get(f"{CROSSREF}/{quote(doi, safe='/')}")
        if m:
            meta = parse_cr(m)
            if meta["title"] and title_in_text(meta["title"], head):
                return meta, "ok"
    guess = llm_metadata(head)
    if guess and guess["title"]:
        q = guess["title"] + (" " + guess["authors"][0]["family"] if guess["authors"] else "")
        res = _cr_get(CROSSREF, {"query.bibliographic": q, "rows": 3})
        best, best_r = None, 0.0
        for item in (res or {}).get("items", []):
            cand = parse_cr(item)
            r = SequenceMatcher(None, _norm(cand["title"]), _norm(guess["title"])).ratio()
            if r > best_r:
                best, best_r = cand, r
        if best and best_r >= 0.85:
            return best, "ok"
        return guess, "review"
    return {}, "none"


TYPE_LABELS = {"Article", "Review", "Conference", "Chapter", "Book", "Thesis", "Report", "Preprint", "Document"}


def pub_type(meta):
    if meta.get("type_label") in TYPE_LABELS:  # set by hand in the editor
        return meta["type_label"]
    t = TYPE_MAP.get(meta.get("cr_type") or "", "Article" if meta.get("journal") else "Document")
    if t == "Article" and (re.search(r"\breview\b", meta.get("title") or "", re.I)
                           or re.search(r"\breviews\b", meta.get("journal") or "", re.I)):
        t = "Review"
    return t


def _ascii(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()


def build_name(meta, original):
    """FirstAuthor_Year_Type when known, otherwise a cleaned version of the original file name."""
    ext = Path(original).suffix.lower()
    if meta.get("authors") and meta.get("year"):
        fam = re.sub(r"[^A-Za-z0-9]+", "", _ascii(meta["authors"][0]["family"])) or "Unknown"
        return f"{fam}_{meta['year']}_{pub_type(meta)}", ext
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", _ascii(Path(original).stem))[:80].strip("_")
    return stem or "document", ext


_ingest_lock = threading.Lock()
def prepare_embeddings():
    if os.getenv("NOTEBOOK_DESKTOP") != "1":
        return
    target = DATA / "semantic-py312"
    if not target.is_dir():
        import tempfile
        with tempfile.TemporaryDirectory(dir=DATA) as stage:
            python = Path(sys.executable).with_name("python.exe")
            command = [str(python), "-m", "pip", "install", "--only-binary=:all:", "--no-compile",
                       "--target", str(Path(stage) / "packages"), "fastembed>=0.6,<1"]
            with (DATA / "semantic-install.log").open("w") as log:
                subprocess.run(command, check=True, stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
            (Path(stage) / "packages").rename(target)
    if str(target) not in sys.path:
        sys.path.append(str(target))


search = Search(db, embed, EMBED_MODEL, prepare_embeddings)


def unique_name(base, ext):
    con = db()
    used = {r["name"] for r in con.execute("SELECT name FROM sources")}
    con.close()
    cand, i = base + ext, 2
    while cand in used or (FILES / cand).exists():
        cand = f"{base}_{i}{ext}"
        i += 1
    return cand


class Duplicate(Exception):
    pass


def ingest(nid, filename, raw):
    """Identify, rename, index and store one document. Shared by the web upload and the inbox."""
    filename = Path(filename).name
    sha = hashlib.sha256(raw).hexdigest()
    con = db()
    dup = con.execute("SELECT name FROM sources WHERE notebook_id=? AND sha256=?", (nid, sha)).fetchone()
    con.close()
    if dup:
        raise Duplicate(f"Same file is already in the library as {dup['name']}")

    T = {}
    t0 = time.time()
    pages = extract_pages(filename, raw)
    full_text = "\n\n".join(t for _, t in pages).strip()
    if not full_text:
        raise ValueError("No extractable text (scanned PDF? OCR is not included).")
    items = [(pg, c) for pg, t in pages for c in chunk_text(t)]
    items = [x for x in items if len(x[1].strip()) >= 80] or items  # drop page numbers / stray fragments
    T["extract"] = time.time() - t0

    t0 = time.time()
    meta, status = get_metadata(filename, pages)
    T["metadata"] = time.time() - t0
    if meta.get("doi"):
        con = db()
        d = con.execute("SELECT name FROM sources WHERE notebook_id=? AND lower(doi)=lower(?)",
                        (nid, meta["doi"])).fetchone()
        con.close()
        if d:
            raise Duplicate(f"This paper (DOI {meta['doi']}) is already in the library as {d['name']}")
    meta["original_name"] = filename

    base, ext = build_name(meta, filename)
    t0 = time.time()
    with _ingest_lock:
        con = db()
        if con.execute("SELECT 1 FROM sources WHERE notebook_id=? AND sha256=?", (nid, sha)).fetchone():
            con.close()  # the same file was ingested by another worker while this one was busy
            raise Duplicate("Same file is already in the library")
        con.close()
        name = unique_name(base, ext)
        con = db()
        if meta.get("doi") and con.execute(
            "SELECT 1 FROM sources WHERE notebook_id=? AND lower(doi)=lower(?)", (nid, meta["doi"])
        ).fetchone():
            con.close()
            raise Duplicate("Another file with this DOI was just imported")
        cur = con.execute(
            "INSERT INTO sources(notebook_id, name, text, n_chunks, file, meta, meta_status, sha256, doi) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (nid, name, full_text, len(items), name if ext == ".pdf" else None, json.dumps(meta), status, sha,
             meta.get("doi") or None),
        )
        sid = cur.lastrowid
        if ext == ".pdf":
            (FILES / name).write_bytes(raw)
        con.executemany(
            "INSERT INTO chunks(source_id, notebook_id, page, text, embedding) VALUES (?,?,?,?,?)",
            [(sid, nid, pg, c, b"") for pg, c in items],
        )
        con.commit()
        con.close()
        if search.enabled:
            search.wake.set()
    T["store"] = time.time() - t0
    T["total"] = sum(T[k] for k in ("extract", "metadata", "store"))
    print(f"indexed {name}: {len(items)} chunks, " + ", ".join(f"{k} {v:.1f}s" for k, v in T.items()), flush=True)
    return {"id": sid, "name": name, "n_chunks": len(items), "meta_status": status, "seconds": round(T["total"], 2)}


# ---------------------------------------------------------------- citations
STOP_WORDS = {"a", "an", "the", "of", "on", "in", "and", "for", "to", "with", "from", "by", "at", "as", "is", "are"}
BIB_TYPES = {"Article": "article", "Review": "article", "Conference": "inproceedings", "Chapter": "incollection",
             "Book": "book", "Thesis": "phdthesis", "Report": "techreport"}
PUBLISHER_FIELD = {"book": "publisher", "techreport": "institution", "phdthesis": "school", "misc": "publisher",
                   "incollection": "publisher", "inproceedings": "publisher"}


def entry_meta(name, meta):
    """Metadata to cite (falls back to the file name). Returns (meta, complete)."""
    meta = meta or {}
    complete = bool(meta.get("title") and meta.get("authors") and meta.get("year"))
    if not meta.get("title"):
        meta = {**meta, "title": Path(name).stem}
    return meta, complete


def bib_key(meta):
    fam = re.sub(r"[^a-z0-9]", "", _ascii(meta["authors"][0]["family"]).lower()) if meta.get("authors") else ""
    word = next((w for w in _norm(meta.get("title", "")).split() if w not in STOP_WORDS and len(w) > 2), "")
    return f"{fam or 'anon'}{meta.get('year') or ''}{word}"


def _bib(s):
    return re.sub(r"([&%#_])", r"\\\1", str(s))


def to_bibtex(meta, key):
    t = pub_type(meta)
    kind = BIB_TYPES.get(t, "misc")
    authors = " and ".join(
        f"{a['family']}, {a['given']}" if a.get("given") else "{" + a["family"] + "}" for a in meta.get("authors", [])
    )
    fields = [("author", _bib(authors)), ("title", "{" + _bib(meta.get("title", "")) + "}")]
    venue = {"inproceedings": "booktitle", "incollection": "booktitle", "article": "journal"}.get(kind)
    if venue and meta.get("journal"):
        fields.append((venue, _bib(meta["journal"])))
    fields += [("year", meta.get("year")), ("volume", meta.get("volume")), ("number", meta.get("issue")),
               ("pages", re.sub(r"\s*[-–—]+\s*", "--", meta["pages"]) if meta.get("pages") else None)]
    if kind in PUBLISHER_FIELD and meta.get("publisher"):
        fields.append((PUBLISHER_FIELD[kind], _bib(meta["publisher"])))
    if t == "Preprint":
        fields.append(("note", "Preprint"))
    fields.append(("doi", meta.get("doi")))
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields if v not in (None, ""))
    return f"@{kind}{{{key},\n{body}\n}}"


def bibtex_many(srcs):
    seen, out = {}, []
    for name, meta in srcs:
        m, complete = entry_meta(name, meta)
        key = bib_key(m)
        n = seen.get(key, 0)
        seen[key] = n + 1
        if n:
            key += chr(ord("a") + n)  # second paper with the same key gets b, third c, ...
        out.append(("" if complete else f"% incomplete metadata for {name}\n") + to_bibtex(m, key))
    return "\n\n".join(out) + "\n"


def initials(given):
    out = []
    for part in (given or "").split():
        if re.fullmatch(r"(?:\w\.)+", part):
            out.extend(c.upper() + "." for c in part.split(".") if c)
        else:
            out.append("-".join(s[0].upper() + "." for s in part.split("-") if s))
    return " ".join(out)


def _end(s):
    s = s.strip()
    return s if s[-1:] in ".?!" else s + "."


def fmt_authors(style, authors):
    names = []
    for a in authors:
        fam, ini = a.get("family", ""), initials(a.get("given", ""))
        if style == "ieee":
            names.append(f"{ini} {fam}".strip())
        else:
            names.append(f"{fam}, {ini}" if ini else fam)
    if not names:
        return ""
    if style == "acs":
        return "; ".join(names)
    if style == "ieee":
        if len(names) > 6:
            return names[0] + " et al."
        if len(names) <= 2:
            return " and ".join(names)
        return ", ".join(names[:-1]) + ", and " + names[-1]
    # APA 7
    if len(names) > 20:
        return ", ".join(names[:19]) + ", … " + names[-1]
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + ", & " + names[-1]


def format_ref(style, meta):
    au = fmt_authors(style, meta.get("authors", []))
    yr = meta.get("year") or "n.d."
    title = (meta.get("title") or "").strip().rstrip(".")
    j, vol, iss, doi = meta.get("journal"), meta.get("volume"), meta.get("issue"), meta.get("doi")
    pg = re.sub(r"\s*[-–—]+\s*", "–", meta["pages"]) if meta.get("pages") else ""
    link = f"https://doi.org/{doi}" if doi else ""
    venue = j or meta.get("publisher") or ""
    if style == "apa":
        parts = [_end(au)] if au else []
        parts += [f"({yr}).", _end(title)]
        if venue:
            parts.append(_end(venue + (f", {vol}" if vol else "") + (f"({iss})" if vol and iss else "")
                              + (f", {pg}" if pg else "")))
        return " ".join(parts + ([link] if link else []))
    if style == "acs":
        parts = [_end(au)] if au else []
        parts.append(_end(title))
        if venue:
            parts.append(_end(f"{venue} {yr}" + (f", {vol}" if vol else "") + (f" ({iss})" if vol and iss else "")
                              + (f", {pg}" if pg else "")))
        return " ".join(parts + ([link] if link else []))
    rest = [venue, f"vol. {vol}" if vol else "", f"no. {iss}" if iss else "", f"pp. {pg}" if pg else "",
            str(meta.get("year") or "n.d."), f"doi: {doi}" if doi else ""]  # IEEE
    return (f"{au}, " if au else "") + f'"{title}," ' + ", ".join(r for r in rest if r) + "."


def parse_authors(s):
    """'Zhang, Jane; Smith, A.' or 'Jane Zhang and A. Smith' -> [{given, family}, ...]"""
    out = []
    for part in re.split(r"\s*;\s*|\s+and\s+|\n", (s or "").strip()):
        part = part.strip()
        if not part:
            continue
        if "," in part:
            fam, giv = [x.strip() for x in part.split(",", 1)]
        else:
            toks = part.split()
            fam, giv = toks[-1], " ".join(toks[:-1])
        out.append({"given": giv, "family": fam})
    return out


# ---------------------------------------------------------------- inbox (drop folder)
STATE = {"current": None, "queued": 0, "done": 0, "failed": [], "duplicates": [], "avg_seconds": None,
         "papers_per_minute": None}
_seen = {}
_active = set()
_state_lock = threading.Lock()
_batch = {"start": None, "count": 0}


def notebook_id(name):
    con = db()
    r = con.execute("SELECT id FROM notebooks WHERE name=?", (name,)).fetchone()
    if r:
        nid = r["id"]
    else:
        nid = con.execute("INSERT INTO notebooks(name) VALUES (?)", (name,)).lastrowid
        con.commit()
    con.close()
    return nid


def inbox_files():
    out = []
    for p in INBOX.rglob("*"):
        rel = p.relative_to(INBOX).parts
        if (p.is_file() and p.suffix.lower() in EXTS and not any(x.startswith(("_", ".", "~")) for x in rel)):
            out.append(p)
    return sorted(out)


def _move(src, dst_dir, note=None):
    dest = dst_dir / src.name
    if dest.exists():
        dest = dst_dir / f"{int(time.time())}_{src.name}"
    shutil.move(str(src), str(dest))
    if note:
        Path(str(dest) + ".txt").write_text(note, encoding="utf-8")


def process(p):
    rel = p.relative_to(INBOX).parts
    nbname = rel[0] if len(rel) > 1 else DEFAULT_NOTEBOOK  # inbox/<name>/x.pdf -> notebook <name>
    with _state_lock:
        _active.add(p.name)
        STATE["current"] = ", ".join(sorted(_active))[:140]
    try:
        r = ingest(notebook_id(nbname), p.name, p.read_bytes())
        p.unlink()  # the renamed copy is safely stored in data/files
        with _state_lock:
            STATE["done"] += 1
            _batch["count"] += 1
            if _batch["start"]:
                elapsed = time.time() - _batch["start"]
                STATE["avg_seconds"] = round(elapsed / _batch["count"], 1)
                STATE["papers_per_minute"] = round(60 * _batch["count"] / max(elapsed, 1), 1)
    except Duplicate as e:
        _move(p, INBOX / "_duplicates")
        with _state_lock:
            STATE["duplicates"] = (STATE["duplicates"] + [{"name": p.name, "error": str(e)}])[-50:]
    except Exception as e:
        try:
            _move(p, INBOX / "_failed", note=str(e))
        except Exception:
            pass
        with _state_lock:
            STATE["failed"] = (STATE["failed"] + [{"name": p.name, "error": str(e)}])[-50:]
    finally:
        with _state_lock:
            _active.discard(p.name)
            STATE["current"] = ", ".join(sorted(_active))[:140] or None
            STATE["queued"] = max(0, STATE["queued"] - 1)
        _seen.pop(p, None)


def scan_once():
    files = inbox_files()
    ready = []
    for p in files:  # only take files whose size stopped changing (copy finished)
        try:
            st = p.stat()
        except OSError:
            continue
        sig = (st.st_size, st.st_mtime)
        if _seen.get(p) == sig and time.time() - st.st_mtime > 2:
            ready.append(p)
        _seen[p] = sig
    STATE["queued"] = len(files)
    if not ready:
        return
    if not _active:  # a new batch starts: reset the speed statistics
        _batch["start"], _batch["count"] = time.time(), 0
    # Several papers are prepared at once: while one waits for Crossref/the LLM, another is being embedded.
    with ThreadPoolExecutor(max_workers=INBOX_WORKERS) as pool:
        list(pool.map(process, ready))


def worker():
    while True:
        try:
            scan_once()
        except Exception as e:
            print("inbox scan error:", e)
        time.sleep(INBOX_SCAN_SECONDS)


@asynccontextmanager
async def lifespan(app):
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=search.worker, daemon=True).start()
    yield


class LocalOnly:
    """Reject untrusted hosts and cross-origin browser requests before parsing uploads."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            h = Headers(scope=scope)
            host = h.get("host", "").lower()
            valid = re.fullmatch(r"(?:127[.]0[.]0[.]1|localhost|\[::1\])(?::[0-9]{1,5})?", host)
            origin = scope["scheme"] + "://" + host
            if (not valid or len(h.getlist("host")) != 1
                    or any(v != origin for v in h.getlist("origin"))
                    or h.get("sec-fetch-site") in ("same-site", "cross-site") and scope["path"].startswith("/api/")
                    or (scope["method"] not in ("GET", "HEAD") and "sec-fetch-site" in h and "origin" not in h)):
                return await PlainTextResponse("Local requests only", 403)(scope, receive, send)
        await self.app(scope, receive, send)


app = FastAPI(title="Local Notebook", lifespan=lifespan)
app.add_middleware(LocalOnly)
if (BASE / "assets").exists():
    app.mount("/assets", StaticFiles(directory=BASE / "assets"), name="assets")


# ---------------------------------------------------------------- API
class NewNotebook(BaseModel):
    name: str


class ChatReq(BaseModel):
    question: str
    history: list[dict] = []
    source_ids: list[int] | None = None
    model: str | None = None


class GenReq(BaseModel):
    confirmed: bool = False
    kind: str
    source_ids: list[int] | None = None
    model: str | None = None
    instruction: str | None = None


class Conn(BaseModel):
    id: str | None = None
    provider: str
    api_key: str | None = None
    base_url: str | None = None
    models: list[str] = []


class SettingsBody(BaseModel):
    import_model: str = ""
    backup: str = ""
    connections: list[Conn]


class ProbeBody(BaseModel):
    provider: str
    api_key: str | None = None
    base_url: str | None = None
    conn_id: str | None = None
    model: str | None = None


@app.get("/")
def index():
    return FileResponse(BASE / "index.html")


class Appearance(BaseModel):
    theme: Literal["system", "light", "dark"] = "system"
    size: Literal[85, 100, 115, 130, 150] = 100


@app.post("/api/appearance")
def set_appearance(body: Appearance):
    value = {"theme": body.theme, "size": body.size}
    with closing(db()) as con, con:
        con.execute("INSERT OR REPLACE INTO preferences VALUES('appearance', ?)", (json.dumps(value),))
    return value


@app.get("/api/config")
def config():
    models = all_models()
    with closing(db()) as con:
        row = con.execute("SELECT value FROM preferences WHERE name='appearance'").fetchone()
    return {"appearance": json.loads(row[0]) if row else None, "version": "0.4.0",
            "models": models, "configured": bool(models), "embed_model": EMBED_MODEL, "app_name": APP_NAME,
            "providers": {k: {"label": v["label"], "key": v["key"], "base_url": v["base_url"], "key_url": v["key_url"]}
                          for k, v in PROVIDERS.items()},
            "extensions": sorted(EXTS)}


def _mask(key):
    return "" if not key else ("••••" + key[-4:] if len(key) > 8 else "••••")


@app.get("/api/settings")
def get_settings():
    settings = load_settings()
    return {"import_model":settings.get("import_model",""), "backup":settings.get("backup",""), "connections": [{"id": c["id"], "provider": c["provider"], "base_url": c.get("base_url", ""),
                             "models": c.get("models", []), "has_key": bool(c.get("api_key")),
                             "key_hint": _mask(c.get("api_key"))} for c in load_settings()["connections"]],
            "env_models": ENV_MODELS}


@app.put("/api/settings")
def put_settings(body: SettingsBody):
    old = {c["id"]: c for c in load_settings()["connections"]}
    out = []
    for c in body.connections:
        if c.provider not in PROVIDERS:
            raise HTTPException(400, f"Unknown provider '{c.provider}'")
        prev = old.get(c.id or "", {})
        key = (c.api_key or "").strip() or prev.get("api_key", "")  # empty field = keep the saved key
        out.append({"id": c.id if c.id in old else uuid.uuid4().hex[:6], "provider": c.provider, "api_key": key,
                    "base_url": (c.base_url or "").strip(), "models": list(dict.fromkeys(m.strip() for m in c.models if m.strip()))})
    choices = {c["id"]+"::"+m:(c["provider"],m) for c in out for m in c["models"]}
    backup = choices.get(body.backup)
    allowed = backup and (backup[0] == "ollama" or
        (backup[0] == "openrouter" and (backup[1] == "openrouter/free" or backup[1].endswith(":free"))))
    save_settings({"connections":out, "import_model":body.import_model if body.import_model in choices else "",
                   "backup":body.backup if allowed else ""})
    return get_settings()


def _probe_creds(b: ProbeBody):
    if b.provider not in PROVIDERS:
        raise HTTPException(400, f"Unknown provider '{b.provider}'")
    key, base = (b.api_key or "").strip(), (b.base_url or "").strip()
    if b.conn_id:  # the browser never sees saved keys, so fall back to the stored one
        c = next((c for c in load_settings()["connections"] if c["id"] == b.conn_id), None)
        if c and c["provider"] == b.provider:
            key = key or c.get("api_key", "")
            base = base or c.get("base_url", "")
    if PROVIDERS[b.provider]["key"] and not key and b.provider != "openrouter":
        raise HTTPException(400, "Paste your API key first.")
    return key, base


@app.post("/api/settings/quota")
def quota(b: ProbeBody):
    if b.provider != "openrouter":
        raise HTTPException(400, "Only OpenRouter reports this quota.")
    key, _ = _probe_creds(b)
    if not key:
        raise HTTPException(400, "Enter your OpenRouter key first.")
    try:
        r = httpx.get("https://openrouter.ai/api/v1/key", headers={"Authorization":"Bearer "+key},timeout=12)
        r.raise_for_status()
        counter = r.json()["data"]["free_model_daily_requests"]
        return {"remaining":int(counter["remaining"]), "limit":int(counter["limit"])}
    except Exception:
        raise HTTPException(502, "Daily quota unavailable. Check your key or OpenRouter Activity.")


@app.post("/api/settings/models")
def settings_models(b: ProbeBody):
    key, base = _probe_creds(b)
    try:
        return {"models": fetch_models(b.provider, key, base)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/settings/test")
def settings_test(b: ProbeBody):
    key, base = _probe_creds(b)
    if not b.model:
        raise HTTPException(400, "Choose a model to test.")
    info = conn_call(b.provider, key, base, b.model)
    reply = llm([{"role": "user", "content": "Reply with the single word: OK"}], max_tokens=20, info=info)
    return {"ok": True, "reply": reply.strip()[:80]}


@app.get("/api/inbox")
def inbox_status():
    return {**STATE, "path": str(INBOX)}


@app.get("/api/notebooks")
def list_notebooks():
    con = db()
    rows = con.execute("SELECT id, name FROM notebooks ORDER BY id DESC").fetchall()
    con.close()
    return [dict(r) for r in rows]


@app.post("/api/notebooks")
def create_notebook(body: NewNotebook):
    con = db()
    cur = con.execute("INSERT INTO notebooks(name) VALUES (?)", (body.name.strip() or "Untitled",))
    con.commit()
    nid = cur.lastrowid
    con.close()
    return {"id": nid, "name": body.name}


@app.delete("/api/notebooks/{nid}")
def delete_notebook(nid: int):
    con = db()
    for r in con.execute("SELECT id, file FROM sources WHERE notebook_id=?", (nid,)).fetchall():
        source_path(r["id"], r["file"]).unlink(missing_ok=True)
    con.execute("DELETE FROM chunks WHERE notebook_id=?", (nid,))
    con.execute("DELETE FROM sources WHERE notebook_id=?", (nid,))
    con.execute("DELETE FROM notebooks WHERE id=?", (nid,))
    con.commit()
    con.close()
    return {"ok": True}


@app.get("/api/notebooks/{nid}/sources")
def list_sources(nid: int):
    con = db()
    rows = con.execute(
        "SELECT id, name, n_chunks, length(text) AS chars, file, meta, meta_status "
        "FROM sources WHERE notebook_id=? ORDER BY id",
        (nid,),
    ).fetchall()
    con.close()
    out = []
    for r in rows:
        d = dict(r)
        d["meta"] = json.loads(d["meta"]) if d["meta"] else {}
        d["type"] = pub_type(d["meta"]) if d["meta"] else ""
        d["has_file"] = source_path(d["id"], d.pop("file")).exists()
        out.append(d)
    return out


@app.get("/api/sources/{sid}/file")
def source_file(sid: int):
    p = source_path(sid)
    if not p.exists():
        raise HTTPException(404, "Original PDF was not stored for this source.")
    return FileResponse(p, media_type="application/pdf")


@app.post("/api/notebooks/{nid}/sources")
def add_source(nid: int, file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in EXTS:
        hint = {".doc": " Save it as .docx first.", ".xls": " Save it as .xlsx first.", ".ppt": " Save it as .pptx first."}.get(ext, "")
        raise HTTPException(400, f"{ext or 'This'} files are not supported (supported: {', '.join(sorted(EXTS))}).{hint}")
    raw = file.file.read()
    try:
        return ingest(nid, file.filename, raw)
    except Duplicate as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, f"Could not read this file: {e}")


@app.delete("/api/sources/{sid}")
def delete_source(sid: int):
    source_path(sid).unlink(missing_ok=True)
    con = db()
    con.execute("DELETE FROM chunks WHERE source_id=?", (sid,))
    con.execute("DELETE FROM sources WHERE id=?", (sid,))
    con.commit()
    con.close()
    return {"ok": True}


class MetaEdit(BaseModel):
    title: str = ""
    authors: str = ""
    year: int | None = None
    journal: str = ""
    volume: str = ""
    issue: str = ""
    pages: str = ""
    doi: str = ""
    type_label: str = ""


def _ids(s):
    return [int(x) for x in re.findall(r"\d+", s or "")]


def _load(ids):
    out = []
    con = db()
    for i in ids:
        r = con.execute("SELECT name, meta FROM sources WHERE id=?", (i,)).fetchone()
        if r:
            out.append((r["name"], json.loads(r["meta"]) if r["meta"] else {}))
    con.close()
    return out


@app.get("/api/cite")
def cite(ids: str, style: str = "apa"):
    srcs = _load(_ids(ids))
    if not srcs:
        raise HTTPException(404, "No such source.")
    incomplete = [n for n, m in srcs if not entry_meta(n, m)[1]]
    if style == "bibtex":
        text = bibtex_many(srcs)
    elif style in ("apa", "acs", "ieee"):
        lines = [format_ref(style, entry_meta(n, m)[0]) for n, m in srcs]
        text = "\n\n".join(sorted(lines, key=str.lower) if style == "apa" else lines)
    else:
        raise HTTPException(400, "style must be apa, acs, ieee or bibtex")
    return {"text": text, "incomplete": incomplete}


@app.get("/api/export.bib")
def export_bib(notebook_id: int | None = None, ids: str = ""):
    idlist = _ids(ids)
    if not idlist:
        con = db()
        idlist = [r["id"] for r in con.execute("SELECT id FROM sources WHERE notebook_id=? ORDER BY name",
                                              (notebook_id,)).fetchall()]
        con.close()
    srcs = _load(idlist)
    if not srcs:
        raise HTTPException(404, "Nothing to export.")
    return Response(bibtex_many(srcs), media_type="application/x-bibtex",
                    headers={"Content-Disposition": 'attachment; filename="library.bib"'})


@app.get("/api/lookup")
def lookup(doi: str):
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi.strip(), flags=re.I)
    m = _cr_get(f"{CROSSREF}/{quote(doi, safe='/')}")
    if not m:
        raise HTTPException(404, "DOI not found in Crossref (or the host has no internet access).")
    meta = parse_cr(m)
    meta["type_label"] = pub_type(meta)
    return meta


@app.patch("/api/sources/{sid}/meta")
def edit_meta(sid: int, body: MetaEdit):
    con = db()
    r = con.execute("SELECT name, file, meta FROM sources WHERE id=?", (sid,)).fetchone()
    con.close()
    if not r:
        raise HTTPException(404, "No such source.")
    meta = json.loads(r["meta"]) if r["meta"] else {}
    meta.update({
        "title": body.title.strip(), "authors": parse_authors(body.authors), "year": body.year,
        "journal": body.journal.strip(), "volume": body.volume.strip() or None, "issue": body.issue.strip() or None,
        "pages": body.pages.strip() or None, "doi": body.doi.strip() or None,
        "type_label": body.type_label if body.type_label in TYPE_LABELS else "",
    })
    with _ingest_lock:
        p = source_path(sid, r["file"])
        name, file = r["name"], r["file"]
        base, _ = build_name(meta, meta.get("original_name") or r["name"])
        ext = p.suffix if p.exists() else Path(r["name"]).suffix
        if base + ext != r["name"]:  # rename to the new Author_Year_Type
            new = unique_name(base, ext)
            if p.exists():
                p.rename(FILES / new)
                file = new
            name = new
        con = db()
        con.execute("UPDATE sources SET name=?, file=?, meta=?, meta_status='edited', doi=? WHERE id=?",
                    (name, file, json.dumps(meta), meta.get("doi"), sid))
        con.commit()
        con.close()
    return {"id": sid, "name": name}


@app.get("/api/semantic")
def semantic_status():
    return {"enabled": search.enabled, "status": search.status if search.enabled else "Off"}


class SemanticSetting(BaseModel):
    enabled: bool


@app.put("/api/semantic")
def semantic_setting(body: SemanticSetting):
    search.configure(body.enabled)
    return semantic_status()


@app.get("/api/notebooks/{nid}/history")
def history(nid: int):
    with closing(db()) as con:
        saved = con.execute("SELECT history FROM conversations WHERE notebook_id=?", (nid,)).fetchone()
        return json.loads(saved[0]) if saved else None


@app.put("/api/notebooks/{nid}/history")
def save_history(nid: int, body: list[dict]):
    with closing(db()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if not con.execute("SELECT 1 FROM notebooks WHERE id=?", (nid,)).fetchone():
            raise HTTPException(404, "Notebook not found")
        if not body:
            con.execute("DELETE FROM conversations WHERE notebook_id=?", (nid,))
            return {"saved": True}
        con.execute("INSERT OR REPLACE INTO conversations VALUES(?,?)", (nid, json.dumps(body[-100:])))
    return {"saved": True}


@app.get("/api/sources/{sid}/preview")
def preview(sid: int, page: int = 1, phrase: str = ""):
    with closing(db()) as con:
        row = con.execute("SELECT file,text FROM sources WHERE id=?", (sid,)).fetchone()
    if not row:
        raise HTTPException(404, "Document removed")
    path = source_path(sid, row["file"])
    if not path.exists() or pymupdf is None:
        return {"text": row["text"]}
    with pymupdf.open(path) as document:
        if not 1 <= page <= len(document):
            raise HTTPException(404, "Page outside document")
        sheet = document[page-1]
        headers = {"X-Page-Count": str(len(document)), "Cache-Control": "no-store"}
        if phrase.strip():
            matches = sheet.search_for(phrase[:500])[:100]
            if matches:
                box = matches[0] * sheet.rotation_matrix
                headers["X-Match-Y"] = str(box.y0 / max(sheet.rect.height, 1))
            for match in matches:
                sheet.add_highlight_annot(match).update()
        scale = min(2, 2000/max(sheet.rect.width, sheet.rect.height, 1))
        image = sheet.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
        return Response(image.tobytes("png"), media_type="image/png",
                        headers=headers)


def fold(text):
    if text.isascii():
        return text.lower()
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c))


class PassageSearch(BaseModel):
    phrase: str
    source_ids: list[int] | None = None


# Match caption-like lines, not every reference to a figure in body text.
FIGURE = re.compile(r"^[ \t]*(fig(?:ure)?\.?[ \t]*S?\d+(?:[.-]\d+)*[a-z]?)(?=[\s.:,()–—-]|$)", re.I | re.M)


def captions(text):
    matches = list(FIGURE.finditer(text))
    for i, match in enumerate(matches):
        end = matches[i+1].start() if i+1 < len(matches) else len(text)
        caption = text[match.start():end].split("\n\n", 1)[0].strip()
        tail = text[match.end():end].lstrip()
        if re.match(r"(shows?|illustrates?|presents?|depicts?|is|was|we|can)\b", tail, re.I):
            continue
        yield match[1], " ".join(caption.split())[:450]


@app.post("/api/notebooks/{nid}/figures")
def find_figures(nid: int, body: PassageSearch):
    params = [nid]
    selection = ""
    if body.source_ids:
        selection = " AND c.source_id IN (SELECT value FROM json_each(?))"
        params.append(json.dumps(body.source_ids))
    query = " ".join(fold(body.phrase).split())
    hits, seen = [], set()
    with closing(db()) as con:
        rows = con.execute(
            "SELECT c.source_id, s.name, c.page, c.text FROM chunks c JOIN sources s ON s.id=c.source_id "
            "WHERE c.notebook_id=? AND c.page IS NOT NULL AND lower(coalesce(s.file,s.name)) LIKE '%.pdf' "
            "AND c.text LIKE '%fig%'" + selection + " ORDER BY c.id", params)
        for row in rows:
            for label, snippet in captions(row["text"]):
                key = (row["source_id"], row["page"], label.casefold())
                if key in seen or query not in fold(snippet):
                    continue
                seen.add(key)
                hits.append({"source_id":row["source_id"], "source":row["name"], "page":row["page"],
                             "phrase":label, "snippet":snippet})
                if len(hits) > 50:
                    return {"hits":hits[:50], "more":True}
    return {"hits":hits, "more":False}


@app.post("/api/notebooks/{nid}/passages")
def find_passages(nid: int, body: PassageSearch):
    phrase = fold(body.phrase.strip())
    if not phrase:
        raise HTTPException(400, "Enter a word or phrase.")
    params = [nid, phrase]
    selection = ""
    if body.source_ids:
        selection = " AND c.source_id IN (SELECT value FROM json_each(?))"
        params.append(json.dumps(body.source_ids))
    con = db()
    try:
        con.create_function("casefold", 1, fold)
        rows = con.execute(
            "SELECT c.source_id, s.name AS source, c.page, c.text AS snippet "
            "FROM chunks c JOIN sources s ON s.id=c.source_id "
            "WHERE c.notebook_id=? AND instr(casefold(c.text), ?) > 0"
            + selection + " ORDER BY s.name, c.page, c.id LIMIT 51", params
        ).fetchall()
        hits = []
        for row in rows[:50]:
            hit = dict(row)
            # Map accent-insensitive matches back to the original PDF spelling.
            offsets = [i for i, char in enumerate(hit["snippet"]) for _ in fold(char)]
            start = fold(hit["snippet"]).find(phrase)
            if start >= 0 and start + len(phrase) <= len(offsets):
                left = offsets[start]
                right = offsets[start + len(phrase) - 1] + 1
                while right < len(hit["snippet"]) and unicodedata.combining(hit["snippet"][right]):
                    right += 1
                hit["phrase"] = hit["snippet"][left:right]
            hits.append(hit)
        return {"hits": hits, "more": len(rows) > 50}
    finally:
        con.close()


SYSTEM_CHAT = (
    "You are a research assistant. Answer ONLY from the numbered source excerpts provided. "
    "You receive text only. For figures cite the caption and figure number when present. Never infer unseen visual details. "
    "Cite the excerpts you use inline like [1] or [2][3]. If the sources do not contain the answer, "
    "say so plainly and name what is missing instead of guessing. Never use outside knowledge, and quote the sources "
    "closely instead of paraphrasing loosely when precision matters. "
    "Reply in the language of the user's question. Use Markdown. "
    "Write every formula in LaTeX: inline as $...$ and display equations as $$...$$. "
    "Never mix LaTeX with plain-text or Markdown formatting inside one formula."
)


def prepare_chat(nid: int, body: ChatReq):
    hits = search.retrieve(nid, body.question, body.source_ids, TOP_K)
    if not hits:
        raise HTTPException(400, "This notebook has no sources yet. Upload a document first.")
    context = "\n\n".join(
        f"[{i + 1}] ({h['name']}{', p.' + str(h['page']) if h['page'] else ''})\n{h['text']}"
        for i, h in enumerate(hits)
    )
    messages = [{"role": "system", "content": SYSTEM_CHAT}]
    for m in body.history[-6:]:
        expected = "user" if messages[-1]["role"] != "user" else "assistant"
        if m.get("role") == expected and isinstance(m.get("content"), str) and m["content"].strip():
            messages.append({"role": expected, "content": m["content"]})
    if messages[-1]["role"] == "user":
        messages.pop()
    messages.append({"role": "user", "content": f"Sources:\n{context}\n\nQuestion: {body.question}"})
    cites = [
        {"n": i + 1, "source_id": h["source_id"], "source": h["name"], "page": h["page"],
         "snippet": h["text"][:300], "figures": [label for label, _ in captions(h["text"])] if h["name"].lower().endswith(".pdf") else []}
        for i, h in enumerate(hits)
    ]
    return messages, cites


@app.post("/api/notebooks/{nid}/chat")
def chat(nid: int, body: ChatReq):
    messages, cites = prepare_chat(nid, body)
    return {"answer": llm(messages, model=body.model), "citations": cites}


CITE_FILES = (" After each claim name the source it comes from in square brackets using its file name, "
              "e.g. [Zhang_2002_Article.pdf]. Use only the sources: if they do not contain what is needed, say what is "
              "missing instead of inventing it. Write in the language of the sources. Use Markdown, and LaTeX ($...$, $$...$$) for formulas.")
GEN_PROMPTS = {
    "summary": "Write a clear, well-structured summary of the sources below. Start with a 3-4 sentence overview, then key points by theme.",
    "study_guide": "Create a study guide from the sources: key concepts with short definitions, a list of important facts, 8 short-answer review questions, and a glossary.",
    "faq": "Write an FAQ (10-12 questions) a newcomer would ask about these sources, with concise answers.",
    "briefing": "Write a briefing document: executive summary, main themes, notable details and figures, open questions.",
    "gaps": "Identify research gaps: questions the sources leave unanswered, conflicting findings, conditions that were not tested, "
            "limitations the authors themselves mention, and promising directions. For each gap say which sources show it.",
    "proposal": "Draft a research proposal grounded in the sources: background, the gap it addresses, objectives, methods, "
                "expected outcomes and risks. Mark clearly what is taken from the sources and what is a suggestion.",
}


def writing_plan(nid: int, body: GenReq, estimate=False):
    if body.kind == "custom":
        if not (body.instruction or "").strip():
            raise HTTPException(400, "Describe what you want written.")
        task = body.instruction.strip()
    elif body.kind in GEN_PROMPTS:
        task = GEN_PROMPTS[body.kind]
    else:
        raise HTTPException(400, f"kind must be one of {list(GEN_PROMPTS) + ['custom']}")
    info = model_info(body.model)
    limit = LOCAL_CONTEXT_CHARS if info[2] else CLOUD_CONTEXT_CHARS  # small local models have small context windows
    scope = "notebook_id=?"
    args = [nid]
    if body.source_ids:
        scope += " AND id IN (SELECT value FROM json_each(?))"
        args.append(json.dumps(body.source_ids))
    with closing(db()) as con:
        con.execute("BEGIN")
        count, chars = con.execute(
            "SELECT count(*),sum(length(name)+length(text)+11) FROM sources WHERE " + scope, args
        ).fetchone()
        if not count:
            raise HTTPException(400, "No sources selected.")
        step = limit // 2
        calls = 1 if chars <= limit else 1 + (chars + step - 1) // step
        if calls > 12:
            raise HTTPException(413, f"This selection needs about {calls} model calls. Select fewer documents (maximum 12 calls before retries).")
        if estimate:
            return {"calls": calls, "documents": count}
        if calls > 1 and not body.confirmed:
            raise HTTPException(409, f"Confirm {calls} model calls before starting.")
        rows = con.execute("SELECT name,text FROM sources WHERE " + scope + " ORDER BY id", args)
        # Derive boundaries from database rows, never from delimiters inside a document.
        pieces, starts = [], {}
        pos = 0
        for row in rows:
            title = f"=== {row['name']} ==="
            piece = f"{title}\n{row['text']}\n\n"
            pieces.append(piece)
            for offset in range((pos // step + 1) * step, pos + len(piece), step):
                starts[offset] = title + " (continued)\n"
            pos += len(piece)
        text = "".join(pieces)
    blocks = []
    if calls > 1:
        blocks = [starts.get(i, "") + text[i:i+step] for i in range(0, len(text), step)]
    return info, task + CITE_FILES, limit, text, blocks


@app.post("/api/notebooks/{nid}/estimate")
def estimate(nid: int, body: GenReq):
    return writing_plan(nid, body, True)


async def model_events(info, messages, limit, retry=False, allow_backup=True):
    from providers import events
    from contextlib import aclosing
    for attempt in range(3 if retry else 1):
        output, reason = "", None
        try:
            async with aclosing(events(info, messages, limit)) as stream:
                async for part, end in stream:
                    reason = end or reason
                    if part:
                        output += part
                        yield {"delta": part}
            if not reason and output:
                raise ValueError("The connection ended before the model finished.")
            final = checked_answer({"choices":[{"message":{"content":output},"finish_reason":reason}]}, "stream")
            if final != output:
                yield {"delta":final[len(output):]}
            return
        except Exception as exc:
            code = getattr(getattr(exc, "response", None), "status_code", None) or getattr(exc, "status_code", None)
            headers = getattr(getattr(exc, "response", None), "headers", {})
            after = headers.get("retry-after", "")
            remaining = headers.get("x-ratelimit-remaining")
            if code in (429, 502, 503, 504) and not output and allow_backup:
                backup = load_settings().get("backup")
                if backup:
                    alt = model_info(backup)
                    if alt[0] != info[0] and (alt[0].startswith("ollama_chat/") or
                            alt[0].startswith("openrouter/") and (alt[0].endswith(":free") or alt[0]=="openrouter/openrouter/free")):
                        yield {"progress":"Switching to your backup · " + alt[0]}
                        async for item in model_events(alt, messages, limit, retry, False):
                            yield item
                        return
            if code in (429, 502, 503, 504) and not after and remaining != "0" and retry and attempt < 2 and not output:
                delay = 3 * (attempt + 1)
                yield {"progress": f"Provider busy. Retrying in {delay} seconds…"}
                await asyncio.sleep(delay)
                continue
            if code in (401, 403):
                detail = "Check your provider key and access to the selected model."
            elif code == 429:
                detail = "Rate limit reached (429). "
                if after.isdigit():
                    detail += f"Retry in {int(after)} seconds. "
                elif after:
                    detail += "Wait until the provider allows another request. "
                if info[0].startswith("openrouter/"):
                    detail += "Check daily quota in Settings → AI models. If requests remain, try openrouter/free or wait for provider capacity."
            elif code == 402:
                detail = "Insufficient credits (402). Select openrouter/free for free OpenRouter requests."
            elif code == 404:
                detail = "Model unavailable (404). Reload the model list."
            elif code in (502,503,504):
                detail = f"Provider unavailable ({code}). Try another model or wait."
            elif type(exc) is ValueError:
                detail = str(exc)
            else:
                detail = "Provider request failed. Check your connection, model and provider settings."
            raise HTTPException(502, detail) from exc


async def writing_events(plan):
    info, task, limit, text, blocks = plan
    notes = []
    for i, block in enumerate(blocks, 1):
        yield {"progress": f"Preparing notes · {i} of {len(blocks)}"}
        prompt = "Condense this excerpt. Keep facts and source file names in brackets.\n\n" + block
        note = ""
        async for event in model_events(info, [{"role":"user","content":prompt}], min(1200, limit // (5*len(blocks))), True):
            if "progress" in event:
                yield event
            else:
                note += event["delta"]
        notes.append(note)
        yield {"note":note}
    if notes:
        text = "\n\n".join(notes)
        if len(text) > limit:
            raise HTTPException(413, "The notes exceed the context budget. Try fewer documents.")
    yield {"progress": "Writing final response…"}
    prompt = f"{task}\n\nSOURCES:\n{text}"
    async for event in model_events(info, [{"role":"user","content":prompt}], 4000, True):
        yield event


async def as_lines(events):
    try:
        async for event in events:
            yield json.dumps(event) + "\n"
        yield '{"done":true}\n'
    except HTTPException as error:
        yield json.dumps({"error":error.detail}) + "\n"


@app.post("/api/notebooks/{nid}/chat/stream")
async def chat_stream(nid: int, body: ChatReq):
    messages, citations = await run_in_threadpool(prepare_chat, nid, body)
    info = model_info(body.model)

    async def sequence():
        yield {"citations":citations}
        async for event in model_events(info, messages, MAX_TOKENS):
            yield event
    return StreamingResponse(as_lines(sequence()), media_type="application/x-ndjson")


@app.post("/api/notebooks/{nid}/generate")
async def generate(nid: int, body: GenReq, stream: bool = False):
    plan = await run_in_threadpool(writing_plan, nid, body)
    events = writing_events(plan)
    if stream:
        return StreamingResponse(as_lines(events), media_type="application/x-ndjson")
    return {"text":"".join([e.get("delta","") async for e in events])}

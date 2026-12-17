<p align="center">
  <img src="docs/cover.svg" width="100%" alt="Local Notebook — Search your documents. Check every answer.">
</p>

<p align="center">
  <a href="https://github.com/hrishis0218/Local-Notebook/releases/latest/download/Local-Notebook-Setup-x64.exe"><img src="docs/download.svg" width="294" alt="Download for Windows x64 (.exe)"></a>
</p>

<p align="center">
  <strong>Windows 10 and 11 · 64-bit · Desktop preview</strong><br>
  <a href="https://github.com/hrishis0218/Local-Notebook/releases">Release notes</a> &nbsp; · &nbsp;
  <a href="#quick-start">Quick start</a> &nbsp; · &nbsp;
  <a href="#ai-and-privacy">AI and privacy</a> &nbsp; · &nbsp;
  <a href="#developer-guide">Run from source</a>
</p>

> **Do I need an API key?** Search and reading work immediately. **AI chat and writing require a model.** Connect a cloud provider with your own API key, or run a local model through Ollama or LM Studio without a cloud key. The installer does not include a model or API credits.

## About Local Notebook

Local Notebook is a desktop library for research papers, team reports and study notes. It keeps a searchable copy of your documents on your computer and lets you check answers against the original pages.

### Find the page you remember

Remember a phrase but can't remember the file? Search a whole folder, open the matching PDF page and see the words highlighted. **Search works without an AI account.** Connect a model when you want to compare documents or turn your notes into a first draft.

<img src="docs/library.png" width="100%" alt="Searching three sample documents for thermal poling and checking the highlighted passage on page two of a PDF">

<p align="center"><em>One search across three sample documents. The matching page opens beside the results.</em></p>

## Quick start

1. **[Download the Windows installer](https://github.com/hrishis0218/Local-Notebook/releases/latest/download/Local-Notebook-Setup-x64.exe)** and open `Local-Notebook-Setup-x64.exe`. The app includes Python and needs Microsoft Edge WebView2. No Docker or terminal setup is required. The preview is unsigned.
2. **Choose Add folder** to import copies of your files. The first import creates a library. Click any count to inspect searchable files, duplicates, skipped items or errors.
3. **Choose Search inside documents** and enter a phrase. Click a result to inspect the source. Tick documents to narrow your search.
4. **Optional · Ask a question.** Open ⚙ Settings, add a provider, load and select a model, test it and save. Choose **Ask about this document** to focus on one file.

**Supported files** &nbsp; PDF · DOCX · PPTX · XLSX · CSV · HTML · TXT · Markdown

| What you want to do | Try this |
| --- | --- |
| Compare reports | Select two reports and ask “Which deadlines changed between these versions? Cite both documents.” |
| Study a topic | Select your lecture notes and choose **Study guide** or **FAQ**. |
| Review research | Ask “Which papers measured the film thickness directly? Quote the method and give the page.” |
| Build a bibliography | Check the paper metadata, then copy APA, ACS or IEEE references or export BibTeX. |

## In development · 0.4

- **OpenRouter** defaults to **Free models only** for new connections. Enable this option on existing connections to remove paid selections. **Check daily quota** reads the provider counter without submitting a prompt.
- **Settings → AI models → Import and backup models** lets you opt into AI metadata extraction and choose an optional backup from saved models. A backup can receive the same document excerpts on rate limits or outages. OpenRouter free models share the daily quota. Leave both options off to avoid automatic requests to additional models.

- In Chat, choose **All documents** to select a smaller set by title, year or author. The Library still manages files.
- Replies arrive gradually. Choose **Stop** to interrupt a request. Completed notes and partial replies remain marked as incomplete. Cloud services may charge for work already started.
- Writing jobs show an estimate before multiple calls. The limit is 12 planned calls, with up to two retries per call for temporary provider failures before any text arrives. Choose fewer documents if prompted.
- The Windows installer opens its own window. For a browser tab, follow **Run from source** below.
- This is a single-user workspace. Tabs using the same workspace share notebook conversations. **Clear chat** removes the saved conversation for that notebook. It does not securely erase backups or storage remnants.

## Desktop 0.3 features

- **Open after installation.** Leave **Launch Local Notebook** selected on the final setup screen to open the app immediately.
- **Reading preferences.** In **Settings → Appearance**, choose system, light or dark mode and a reading size from 85% to 150%. Use **Save appearance**. The **About** tab shows the installed version.
- **Find a graph.** Choose **Search inside documents → PDF figures**. Browse or enter caption words such as “Raman spectrum”. Open a match to see the original PDF page with its figure label highlighted. Chat also offers figure links for detectable captions in retrieved passages.

Figure lookup uses indexed caption text. It can miss scans, unusual labels, short captions or text split across passages, and may match references in the body. The model receives text excerpts and cannot read values directly from a graph.

## Windows download and publisher

This preview is unsigned. Windows may show an unrecognised publisher warning. Only download from the [project releases](https://github.com/hrishis0218/Local-Notebook/releases). For releases with a SHA-256 file, compare it with the output of the following PowerShell command in the download folder.

```powershell
Get-FileHash .\Local-Notebook-Setup-x64.exe -Algorithm SHA256
```

A matching hash checks that the file matches the release. It does not establish a verified publisher identity. If the hash differs or Windows reports a specific threat, stop and report the issue.

## AI and privacy

| Mode | Setup | What happens |
| --- | --- | --- |
| **Text search** | No model or key | Searches indexed passages on your computer. |
| **Local AI** | [Ollama](https://ollama.com), LM Studio, llama.cpp or vLLM | Sends prompts and excerpts to the local server you configure. |
| **Cloud AI** | Gemini, OpenAI, Claude, Groq or OpenRouter | Sends prompts and document content to your selected provider. API limits and charges may apply. |

Files, extracted text, chat history and optional embeddings are stored locally. API keys are saved in `data/settings.json`. Keep that file private.

> [!IMPORTANT]
> PDF identification can contact Crossref. In the 0.4 preview, AI metadata extraction is off by default. Earlier versions may send opening excerpts to a configured model. If your documents are confidential, review your provider settings **before** adding a folder. Check important AI claims against the cited pages.

<details>
<summary><strong>Library location, backups and semantic search</strong></summary>

The Windows preview stores its workspace in `%LOCALAPPDATA%\Local Notebook Preview`. Close the app before copying the workspace for backup. To migrate from an older source installation, copy its data folder into an empty preview workspace before first use. Keep the original backup. Older browser-only conversations remain in the original browser profile.

Enable **Semantic search** to retrieve related passages even when the wording differs. First use downloads FastEmbed dependencies and model files. Turning it off keeps those files for reuse.

</details>

<details>
<summary><strong>Watch a folder and organise papers</strong></summary>

- **Drop folder:** copy PDFs into the `inbox/` folder shown in the sidebar. Each file is identified, renamed, indexed and removed
  from the inbox. Files in `inbox/Glass/` go to a notebook called `Glass`. Duplicates end up in `inbox/_duplicates/`,
  unreadable files in `inbox/_failed/` (with a note saying why).

The app looks up each DOI in Crossref. If the lookup fails, it can use a configured model to identify the paper from the opening pages and search Crossref again. Papers that could not be identified for sure
are marked ⚠; fix them with the ✎ button (or paste a DOI and press *Look up*).

</details>

<details>
<summary><strong>Known limitations</strong></summary>

- Scanned PDFs without a text layer are rejected (no OCR yet). Excel files index the first 50,000 rows of each sheet.
- Writing tasks over a very large selection are condensed first, so details can be lost; select fewer papers for precise work.
- Text after the "References" heading is not indexed, including appendices placed after it.
- Answers can be wrong. Check important details in the original (the citation numbers open the exact page).
- ACS output uses full journal names (no CAS abbreviations) and plain text without italics.
- No user accounts or login yet. By default the app listens on `127.0.0.1` only. Do not expose it to the internet.

</details>

## Developer guide

<details>
<summary><strong>Run from source on Windows, macOS or Linux</strong></summary>

You need **Python 3.10 or newer** ([python.org](https://www.python.org/downloads/); on Windows tick "Add python.exe to PATH").

1. Download this repository (green **Code** button, then *Download ZIP*) and unzip it, or `git clone` it.
2. Start it:
   - **Windows:** double-click `start.bat`
   - **Mac / Linux:** run `./start.sh` (once: `chmod +x start.sh`)
3. The first start installs what it needs (a few minutes). Your browser then opens the app by itself.
4. Optionally click the gear icon to connect an AI model. Pick a provider, paste your API key, press **Load available models**, tick the
   models you want, press **Test**, then **Save**. That's all; you can change it later with the gear icon.
5. Add files and search. Chat requires a model.

Keep the black start window open while you use the app; close it to stop. Next time, just double-click `start.bat` again.

The browser version loads display libraries from a CDN. The desktop installer bundles them locally.

</details>

<details>
<summary><strong>Configuration and search internals</strong></summary>

Everything above works without a `.env` file. Copy `.env.example` to `.env` only if you want to change one of these:

| Setting | Meaning |
|---|---|
| `LLM_MODEL`, `LLM_MODELS` | Models for scripted/server installs (LiteLLM names, key in the usual variable such as `GEMINI_API_KEY`); they show up next to the ones set in the app |
| `APP_NAME` | Name shown in the sidebar and browser tab (e.g. your lab) |
| `EMBED_MODEL` | Local embedding model. The default is English-focused; for other languages use `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`. Changing it requires re-indexing |
| `TOP_K` | How many passages are given to the model per question (default 8) |
| `DEFAULT_NOTEBOOK` | Notebook for files dropped directly in `inbox/` (default `Library`) |
| `INBOX_WORKERS` | Papers prepared in parallel (default 3) |
| `CROSSREF_MAILTO` | Optional email sent to Crossref as a courtesy |

### How it works

The importer extracts text, resolves available metadata, checks duplicates and saves searchable passages in SQLite. Chat ranks passages with FTS5 and combines keyword and vector ranking when the optional index is ready. Phrase search matches literal strings within individual passages. Metadata lookup can delay an import when a network provider is slow. The desktop uses direct HTTP clients for the listed providers. The source version uses LiteLLM.

</details>

<details>
<summary><strong>Build the Windows installer</strong></summary>

The GitHub workflow builds the Inno Setup version on Windows, checks the installed window and text search, then uploads an installer artifact. Push to `desktop-v0.3` or `main`, or run **Build Windows installer** manually. Tags matching `v*` attach the tested installer to a draft release. The preview is unsigned. The cross-built NSIS variant uses the same bundle. To reproduce it, place the x64 Python 3.12.10 embedded distribution in `bundle/runtime`, install the Windows requirements into its `Lib/site-packages` and install the frontend packages listed in the workflow under `vendor`. Run `python windows/icon.py` with Pillow, then `python windows/assemble.py` and `makensis windows/preview.nsi` from the repository root.

</details>

### Roadmap

Planned features include shared libraries with password protection and OCR for scanned documents.

---

[MIT licence](LICENSE) &nbsp; · &nbsp; [Changelog](CHANGELOG.md) &nbsp; · &nbsp; [Report an issue](https://github.com/hrishis0218/Local-Notebook/issues/new)

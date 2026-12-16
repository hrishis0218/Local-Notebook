# Local Notebook

A private AI research assistant that **works only from the documents you give it**. Add your papers, reports, notes,
spreadsheets and slides, then ask questions, search across everything, write summaries, essays or proposals, or look for
research gaps. Every answer points to **where it came from**, and a click opens the original at that page.

- **Grounded in your sources.** The assistant is instructed to answer only from your documents, to say so when they don't
  contain the answer, and to cite each statement. No tool can promise zero mistakes, so the citations are there for you to
  check, one click away.
- **Local storage.** Files, extracted text and embeddings are stored on disk. Cloud chat and writing send document content to your chosen provider. Metadata identification can contact Crossref and send opening excerpts to a configured model. The Windows package includes its display libraries. The source web interface loads them from a CDN.
- **Find a passage without AI.** Click **Search inside documents…** to search indexed passages in the current notebook or ticked documents. Search ignores case, treats punctuation literally and shows up to 50 matching passages with source links.
- **Bring your own AI.** Use a cloud model (Claude, Gemini, OpenAI, OpenRouter) with your own API key, so you don't need a
  powerful computer, or a local one (Ollama, LM Studio, llama.cpp). Choose it in the app; no files to edit.
- **Many formats:** PDF, Word, PowerPoint, Excel, CSV, HTML, text and Markdown.
- **Made for large libraries:** drop hundreds of files in, find passages instantly, filter by title, author or year.
- **Research extras:** papers are identified through their DOI and renamed `Author_Year_Type.pdf`; one click gives APA, ACS,
  IEEE or BibTeX; math is rendered; summaries, study guides, FAQs, research gaps, proposals, or any custom writing task.

## Windows desktop preview 0.2.1 (x64)

Run the preview installer and open **Local Notebook Preview** from Start or the desktop. It runs the bundled Python service on a loopback port and opens a WebView2 window. Closing the window stops the service. You need the Microsoft Edge WebView2 Runtime. If a DLL error mentions MSVCP140, install the Microsoft Visual C++ x64 Redistributable.

1. Choose **Add folder** to import copies into your current notebook. With no notebooks yet, the first import creates Library. Click a status count to inspect the latest batch, including skipped files, failures and duplicates.
2. Select **Search inside documents**. Enter a phrase and choose a result to see the matching page. The preview renders a PDF page as an image. Some text, including line breaks, ligatures and hyphenated words, may differ between the extracted text and the highlighted page.
3. Choose **Ask about this document** to restrict chat to this file. Connect an AI provider with the gear icon. Clear the selection in Library to use all notebook documents.
4. **Semantic search** is optional. Enabling it downloads FastEmbed dependencies from PyPI, then model files on first use. Check the sidebar for indexing status. Turning it off keeps the files for reuse.

The preview uses its own folder at `%LOCALAPPDATA%\Local Notebook Preview`. It starts empty. For a migration, close both versions and copy your earlier data folder to the empty preview workspace before first use. Keep the original as a backup. Browser conversations from earlier versions are available only in the original browser profile and origin. New conversations are saved in SQLite.

### Building for Windows

The GitHub workflow builds the Inno Setup version on Windows, checks the installed window and text search, then uploads an installer artifact. Push to `desktop-v0.2` or `main`, or run **Build Windows installer** manually. Tags matching `v*` attach the tested installer to a draft release. The preview is unsigned. The cross-built NSIS variant uses the same bundle. To reproduce it, place the x64 Python 3.12.10 embedded distribution in `bundle/runtime`, install the Windows requirements into its `Lib/site-packages` and install the frontend packages listed in the workflow under `vendor`. Run `python windows/icon.py` with Pillow, then `python windows/assemble.py` and `makensis windows/preview.nsi` from the repository root.

## Running from source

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

### Choosing an AI model

| You want | Pick in the setup window | Notes |
|---|---|---|
| Best quality, no powerful computer | Anthropic, Google Gemini, OpenAI or OpenRouter | Needs an API key (billed per use, separate from chat subscriptions). The window links to where to get one |
| Everything on your own machine | **Ollama** | Install [Ollama](https://ollama.com), run `ollama pull <model>` once, then choose it. No key |
| LM Studio / llama.cpp / vLLM | **Other local server** | Start its local server and paste its address (usually ending in `/v1`) |

Keys are stored only on your computer, in `data/settings.json`, and are never shown again in the page. You can connect several
providers and switch models in the chat box. Small local models have short memory, so the app sends them less text per
summary; answers from small models are usually weaker than from the big cloud ones.

## Adding papers

- **Add files** button, or the `+` in the chat box (PDF, Word, PowerPoint, Excel, CSV, HTML, TXT, MD; old .doc/.xls/.ppt files must be saved in the new format first).
- **Drop folder:** copy PDFs into the `inbox/` folder next to `app.py`. Each file is identified, renamed, indexed and removed
  from the inbox. Files in `inbox/Glass/` go to a notebook called `Glass`. Duplicates end up in `inbox/_duplicates/`,
  unreadable files in `inbox/_failed/` (with a note saying why).

How a paper is identified: the DOI on the first pages is looked up in Crossref (free, needs internet). Without a DOI the
cloud model reads the first pages and the result is matched against Crossref. Papers that could not be identified for sure
are marked ⚠; fix them with the ✎ button (or paste a DOI and press *Look up*).

## Advanced settings (`.env`, optional)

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

## How it works

The importer extracts text, resolves available metadata, checks duplicates and saves searchable passages in SQLite. Chat ranks passages with FTS5 and combines keyword and vector ranking when the optional index is ready. Phrase search matches literal strings within individual passages. Metadata lookup can delay an import when a network provider is slow. The desktop uses direct HTTP clients for the listed providers. The source version uses LiteLLM.

## Limitations

- Scanned PDFs without a text layer are rejected (no OCR yet). Excel files index the first 50,000 rows of each sheet.
- Writing tasks over a very large selection are condensed first, so details can be lost; select fewer papers for precise work.
- Text after the "References" heading is not indexed, including appendices placed after it.
- Answers can be wrong. Check important details in the original (the citation numbers open the exact page).
- ACS output uses full journal names (no CAS abbreviations) and plain text without italics.
- No user accounts or login yet. By default the app listens on `127.0.0.1` only. Do not expose it to the internet.

## Roadmap

Streaming answers, figure search (find a graph or schematic by caption and show it with its
paper), shared server mode with a lab password, OCR.

## License

MIT, see `LICENSE`.

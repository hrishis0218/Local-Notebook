# Changelog

## 0.4.0 • Development preview

- Added streaming chat, Stop, a searchable document picker and writing progress with call estimates and limits.
- Fall back to keyword retrieval when embeddings fail. Match accented text in passage searches.
- Handle empty and truncated source replies. Clear stored conversations and handle deleted notebooks.
- Limit HTTP access to local hosts and reject foreign browser requests. Pin browser libraries and check Windows Python versions.

## 0.3.0 • Preview

- Launch the app from the final Windows setup screen.
- Added persistent reading size and theme preferences, plus About and AI setup guidance.
- Find indexed PDF captions, follow figure links from chat and view highlighted labels on the original pages.
- Windows builds include SHA-256 checksums. The installer remains unsigned.

## 0.2.1 • Desktop preview

- Folder imports skip Git internals and unsupported file types before upload. Select Failed to see errors grouped by cause.
- Added Groq and improved messages for empty replies, truncated answers and provider rate limits.
- Windows builds include both fixes. No separate patches are needed.

## 0.2.0 • Desktop preview

- Added full-text search, optional semantic indexing, PDF page previews and saved conversations.
- Bundled the desktop runtime and browser assets for Windows x64.

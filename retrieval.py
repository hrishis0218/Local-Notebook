"""Full-text index and optional background embeddings, shared by desktop and web."""
import heapq
import re
import threading
from contextlib import closing



def migrate(con):
    con.executescript("""
        BEGIN IMMEDIATE;
        CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(
            text, content='chunks', content_rowid='id', tokenize='unicode61'
        );
        CREATE TRIGGER IF NOT EXISTS passages_delete AFTER DELETE ON chunks BEGIN
            INSERT INTO passages(passages,rowid,text) VALUES('delete',old.id,old.text);
        END;
        CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS conversations (
            notebook_id INTEGER PRIMARY KEY REFERENCES notebooks(id) ON DELETE CASCADE,
            history TEXT NOT NULL);
    """)
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='passages_insert'").fetchone():
        con.execute("INSERT INTO passages(passages) VALUES('rebuild')")
        con.execute("""CREATE TRIGGER passages_insert AFTER INSERT ON chunks BEGIN
            INSERT INTO passages(rowid,text) VALUES(new.id,new.text);
        END""")
    con.commit()


class Search:
    def __init__(self, connect, embed, model, prepare):
        self.connect = connect
        self.embed = embed
        self.prepare = prepare
        self.model = model
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.status = 'Off'
        with closing(connect()) as con:
            row = con.execute("SELECT value FROM preferences WHERE name='semantic'").fetchone()
            self.enabled = bool(row and row[0] == '1')

    def configure(self, enabled):
        with self.lock, closing(self.connect()) as con, con:
            con.execute("INSERT OR REPLACE INTO preferences VALUES('semantic',?)", (str(int(enabled)),))
            self.enabled = enabled
            self.status = 'Preparing' if enabled else 'Off'
            self.wake.set()

    def worker(self):
        self.wake.set()
        while self.wake.wait():
            self.wake.clear()
            if not self.enabled:
                continue
            try:
                self.status = 'Preparing semantic search'
                self.prepare()
                with closing(self.connect()) as con:
                    with con:
                        current = con.execute("SELECT value FROM preferences WHERE name='model'").fetchone()
                        if current and current[0] != self.model:
                            con.execute("UPDATE chunks SET embedding=x''")
                        con.execute("INSERT OR REPLACE INTO preferences VALUES('model',?)", (self.model,))
                    while self.enabled:
                        rows = con.execute("SELECT id,text FROM chunks WHERE length(embedding)=0 LIMIT 32").fetchall()
                        if not rows:
                            self.status = 'Ready'
                            break
                        self.status = 'Indexing in background'
                        vectors = self.embed([row['text'] for row in rows])
                        with con:
                            con.executemany("UPDATE chunks SET embedding=? WHERE id=? AND text=?",
                                            [(v.tobytes(), r['id'], r['text']) for r, v in zip(rows, vectors)])
            except Exception as exc:
                self.status = 'Could not index. Check your connection and retry. ' + str(exc)[:150]

    def retrieve(self, nid, question, ids, k):
        words = re.findall(r'\w+', question.casefold())
        ignored = set('what how why when where from which about this that these are the and for with did does was were'.split())
        terms = list(dict.fromkeys(w for w in words if w not in ignored))[:32]
        scope = 'c.notebook_id=?'
        args = [nid]
        if ids:
            scope += ' AND c.source_id IN (' + ','.join('?' for _ in ids) + ')'
            args.extend(ids)
        fields = 'SELECT c.id,c.source_id,c.page,c.text,s.name FROM chunks c JOIN sources s ON s.id=c.source_id '
        with closing(self.connect()) as con:
            hits = []
            if terms:
                query = ' OR '.join(f'"{term}"' for term in terms)
                hits = con.execute(fields + 'JOIN passages ON passages.rowid=c.id WHERE passages MATCH ? AND '
                                   + scope + ' ORDER BY rank LIMIT ?', (query, *args, k)).fetchall()
            if self.enabled and self.status == 'Ready':
                try:
                    import numpy as np
                    vector = self.embed([question])[0]
                    rows = con.execute('SELECT c.id,c.embedding FROM chunks c WHERE ' + scope +
                                       ' AND length(c.embedding)=?', (*args, vector.nbytes))
                    scores = ((float(np.frombuffer(r[1], dtype=np.float32) @ vector), r[0]) for r in rows)
                    best = heapq.nlargest(k, scores)
                    if best:
                        ranked = {r['id']: 1/(60+i) for i, r in enumerate(hits)}
                        for i, (_, key) in enumerate(best):
                            ranked[key] = ranked.get(key, 0) + 1/(60+i)
                        keys = sorted(ranked, key=ranked.get, reverse=True)[:k]
                        hits = [con.execute(fields + 'WHERE c.id=? AND ' + scope, (key, *args)).fetchone() for key in keys]
                except Exception:
                    # Optional vector model may be unavailable even after a successful index.
                    self.status = 'Could not run semantic search. Using keywords. Retry when online.'
            if not hits:
                hits = con.execute(fields + 'WHERE ' + scope + ' ORDER BY c.page,c.id LIMIT ?', (*args, k)).fetchall()
            return [dict(row) for row in hits if row]

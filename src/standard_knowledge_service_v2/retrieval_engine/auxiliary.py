"""Bounded second-stage ranking. Never add candidates or raise evidence scores."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import logging
from math import log1p
import re
import sqlite3
from threading import Lock
from .scope_signal import scope_scores

log = logging.getLogger(__name__)


def bigrams(text):
    text = re.sub(r'\W', '', text.lower())
    return Counter(text[i:i+2] for i in range(len(text)-1))


def bm25(query, texts):
    docs = [bigrams(t) for t in texts]
    avg = sum(sum(d.values()) for d in docs) / len(docs) or 1
    freq = Counter(term for doc in docs for term in doc)
    terms = bigrams(query)
    def score(doc):
        k = 1.5 * (.25 + .75 * sum(doc.values()) / avg)
        return sum(log1p((len(docs)-freq[t]+.5)/(freq[t]+.5)) * 2.5*doc[t]/(doc[t]+k)
                   for t in terms if t in doc)
    return [score(d) for d in docs]


class AuxiliaryRanker:
    def __init__(self, model_dir, cache, semantic=True, *, scope_weight=0.):
        if not 0 <= scope_weight <= 1:
            raise ValueError("适用条件权重必须在 0 到 1 之间")
        self.scope_weight = scope_weight
        self.path, self.cache = model_dir, cache
        self.semantic = semantic
        self.lock = Lock()
        self.model = None
        self.disabled = False

    def _load(self):
        if not (self.path / 'modules.json').is_file():
            raise FileNotFoundError(self.path)
        from sentence_transformers import SentenceTransformer
        fingerprint = sha256()
        for f in sorted(self.path.rglob('*')):
            if f.is_file() and f.suffix in ('.json', '.safetensors', '.bin', '.txt'):
                fingerprint.update(str(f.relative_to(self.path)).encode())
                with f.open('rb') as stream:
                    for block in iter(lambda: stream.read(1024*1024), b''):
                        fingerprint.update(block)
        self.prefix = fingerprint.hexdigest()
        self.model = SentenceTransformer(str(self.path.resolve()), device='cpu',
                                         local_files_only=True, trust_remote_code=False)

    def _vectors(self, query, texts):
        import numpy as np
        if self.model is None:
            self._load()
        self.cache.parent.mkdir(exist_ok=True, parents=True)
        keys = [sha256((self.prefix + t).encode()).hexdigest() for t in texts]
        with closing(sqlite3.connect(self.cache, timeout=2)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, value BLOB)')
            found = {}
            for k in set(keys):
                row = db.execute('SELECT value FROM vectors WHERE key=?', (k,)).fetchone()
                if row and len(row[0]) == 256*4:
                    v = np.frombuffer(row[0], dtype='<f4')
                    if np.isfinite(v).all() and abs(np.linalg.norm(v)-1) < .001:
                        found[k] = v
            missing = {k:t for k,t in zip(keys,texts) if k not in found}
            vectors = np.asarray(self.model.encode([query, *missing.values()], batch_size=12,
                normalize_embeddings=True, show_progress_bar=False), dtype='<f4')
            if vectors.shape != (len(missing)+1, 256) or not np.isfinite(vectors).all():
                raise ValueError('Invalid local SBERT vectors')
            for k,v in zip(missing, vectors[1:]):
                found[k] = v
                db.execute('INSERT OR REPLACE INTO vectors VALUES (?,?)', (k, v.tobytes()))
            return np.stack([found[k] for k in keys]) @ vectors[0], len(missing)

    def semantic_scores(self, query, texts):
        """Share one local encoder and one failure policy for entities and rules."""
        if not self.semantic or not texts:
            return None
        with self.lock:
            if self.disabled:
                return None
            try:
                return self._vectors(query, texts)
            except Exception as exc:
                self.disabled = True
                log.warning('本地语义模型不可用，回退词法匹配与BM25：%s', type(exc).__name__)
                return None

    def rank(self, query, hits, intent, *, vector_weight=.8, structural_weight=.2):
        if len(hits)<2 or intent=='instruction':
            return hits, {'mode':'original'}
        pool = hits[:30]
        texts = [h.rule.content for h in pool]
        numeric = re.search(r'\d\s*(?:km/h|m/s|ms|[kKmM]?[wWvVA]|℃|%|毫米|秒|[μµ]?[FΩ]|pC|档|年版)', query)
        mode, encoded = 'bm25', 0
        if self.semantic and not numeric and vector_weight:
            result = self.semantic_scores(query, texts)
            if result is not None:
                scores, encoded = result
                mode = 'sbert'
            else:
                mode = 'bm25_fallback'
        if mode != 'sbert':
            scores = bm25(query, texts)
        # The auxiliary signal changes order, never the calibrated evidence score.
        scale = 1 if mode == 'sbert' else max(scores) or 1
        combined = [vector_weight * float(score) / scale +
                    structural_weight * getattr(hit, 'structural_score', 0.)
                    for score, hit in zip(scores, pool)]
        order = sorted(range(len(pool)), key=lambda i: -combined[i])
        ranks = {idx:r for r,idx in enumerate(order,1)}
        # Normalize by the RRF maximum (two lists, rank constant 60).
        scope = scope_scores(query, pool) if self.scope_weight else [0.] * len(pool)
        bonus = self.scope_weight * structural_weight / (vector_weight + structural_weight) * (2 / 61)
        fused = sorted(range(len(pool)), key=lambda i: -(1/(61+i)+1/(60+ranks[i])+bonus*scope[i]))
        return [pool[i] for i in fused]+hits[len(pool):], {'mode':mode, 'encoded':encoded,
            'weights': [vector_weight, structural_weight],
            'scope_weight': self.scope_weight,
            'pool':len(pool), 'top_changed':fused[0]!=0}

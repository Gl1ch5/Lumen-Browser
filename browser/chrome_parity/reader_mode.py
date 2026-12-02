"""Clean Reader Mode toggle JS and persistent Reading List (Chrome-parity read-later manager)."""

from __future__ import annotations

import sqlite3
import threading
import time
from typing import Any

from ..paths import get_db_path

READER_MODE_TOGGLE_JS = r"""
(() => {
  const existing = document.getElementById('lumen-reader-overlay');
  if (existing) {
    existing.remove();
    document.documentElement.style.overflow = '';
    return 'off';
  }
  const title = (document.querySelector('h1')?.innerText || document.title || '').trim();
  const candidates = Array.from(document.querySelectorAll('article, main, [role="main"], .post, .article, .content'));
  let root = candidates.sort((a, b) => (b.innerText || '').length - (a.innerText || '').length)[0] || document.body;
  const blocks = [];
  const walker = root.querySelectorAll('h1, h2, h3, p, pre, blockquote, ul, ol, img');
  const seen = new Set();
  walker.forEach((el) => {
    if (el.closest('nav, header, footer, aside, script, style, [role="navigation"]')) return;
    const tag = el.tagName.toLowerCase();
    if (tag === 'img') {
      const src = el.currentSrc || el.src;
      if (src && el.naturalWidth >= 180 && !seen.has(src)) {
        seen.add(src);
        blocks.push(`<figure style="margin:18px 0"><img src="${src.replace(/"/g, '&quot;')}" style="max-width:100%;border-radius:8px;display:block" /></figure>`);
      }
      return;
    }
    const txt = (el.innerText || '').trim();
    if (!txt || txt.length < (tag === 'p' ? 28 : 4) || seen.has(txt)) return;
    seen.add(txt);
    const safe = txt.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    if (tag === 'pre') blocks.push(`<pre style="padding:12px 14px;border-radius:8px;background:rgba(128,128,128,0.12);overflow:auto;font-size:13px">${safe}</pre>`);
    else if (tag === 'blockquote') blocks.push(`<blockquote style="margin:14px 0;padding-left:14px;border-left:3px solid #3b82f6;opacity:0.9">${safe}</blockquote>`);
    else if (tag.startsWith('h')) blocks.push(`<${tag} style="margin:22px 0 8px;line-height:1.3">${safe}</${tag}>`);
    else blocks.push(`<p style="margin:0 0 14px">${safe}</p>`);
  });

  if (!blocks.length) {
    const raw = (document.body.innerText || '').trim().slice(0, 20000);
    blocks.push(`<p style="white-space:pre-wrap">${raw.replace(/&/g, '&amp;').replace(/</g, '&lt;')}</p>`);
  }

  const dark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  const ov = document.createElement('div');
  ov.id = 'lumen-reader-overlay';
  ov.style.cssText = [
    'position:fixed', 'inset:0', 'z-index:2147483646', 'overflow-y:auto',
    `background:${dark ? '#141416' : '#fafaf9'}`,
    `color:${dark ? '#e4e4e7' : '#18181b'}`,
    'font:400 17px/1.7 "Segoe UI",Georgia,serif',
    'padding:40px 20px 80px'
  ].join(';');
  ov.innerHTML = `
    <div style="max-width:700px;margin:0 auto">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:24px;padding-bottom:12px;border-bottom:1px solid ${dark ? 'rgba(255,255,255,0.1)' : 'rgba(0,0,0,0.1)'};font-family:'Segoe UI',Inter,sans-serif;font-size:13px">
        <span style="opacity:0.7">${location.hostname} · Режим чтения</span>
        <button id="lumenReaderClose" style="padding:6px 12px;border-radius:6px;border:1px solid ${dark ? 'rgba(255,255,255,0.18)' : 'rgba(0,0,0,0.18)'};background:transparent;color:inherit;cursor:pointer;font-weight:500">Выйти из режима чтения</button>
      </div>
      <h1 style="font-size:28px;line-height:1.25;margin:0 0 22px;font-weight:600">${title.replace(/&/g, '&amp;').replace(/</g, '&lt;')}</h1>
      <div>${blocks.join('')}</div>
    </div>
  `;
  document.documentElement.style.overflow = 'hidden';
  document.documentElement.appendChild(ov);
  document.getElementById('lumenReaderClose').onclick = () => {
    ov.remove();
    document.documentElement.style.overflow = '';
  };
  return 'on';
})();
"""


class ReadingListManager:
    """Persistent read-later list stored in SQLite."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path or get_db_path()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS reading_list (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL DEFAULT '',
                    favicon TEXT NOT NULL DEFAULT '',
                    is_read INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_reading_created ON reading_list(created_at DESC);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def add(self, url: str, title: str = "", favicon: str = "") -> dict[str, Any]:
        u = str(url or "").strip()
        if not u:
            raise ValueError("url is required")
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO reading_list(url, title, favicon, is_read, created_at)
                VALUES (?, ?, ?, 0, ?)
                ON CONFLICT(url) DO UPDATE SET
                    title = CASE WHEN excluded.title != '' THEN excluded.title ELSE title END,
                    favicon = CASE WHEN excluded.favicon != '' THEN excluded.favicon ELSE favicon END
                """,
                (u, title.strip() or u, favicon, time.time()),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM reading_list WHERE url = ?", (u,)).fetchone()
        return dict(row) if row else {"url": u, "title": title}

    def list_items(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM reading_list ORDER BY is_read ASC, created_at DESC"
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "url": r["url"],
                "title": r["title"],
                "favicon": r["favicon"],
                "is_read": bool(r["is_read"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def set_read(self, item_id: int, is_read: bool) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE reading_list SET is_read = ? WHERE id = ?",
                (1 if is_read else 0, int(item_id)),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete(self, item_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM reading_list WHERE id = ?", (int(item_id),))
            self._conn.commit()
            return cur.rowcount > 0

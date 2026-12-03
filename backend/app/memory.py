from __future__ import annotations

import json
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STAGES = ((0, "初识"), (20, "熟悉"), (40, "心动"), (60, "恋人"), (80, "深爱"))
TOPICS = (
    "工作", "上班", "加班", "老板", "同事", "学习", "考试", "学校", "论文",
    "猫", "狗", "宠物", "海边", "旅行", "游戏", "电影", "音乐", "唱歌",
    "咖啡", "奶茶", "火锅", "吃饭", "睡觉", "失眠", "天气", "下雨", "朋友",
    "家人", "妈妈", "爸爸", "生日", "纪念日", "前任", "恋爱", "减肥", "运动",
)
RITUALS = ("早安", "午安", "晚安", "想你", "抱抱", "亲亲", "爱你", "宝贝", "乖")
STOP = set("的了是我你他她它在有和就都而及与着或一个上这那什么怎么可以吗呢吧啊呀哦嗯很也还又把被给让从对说要想会能没不")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stage_for(affection: int) -> str:
    name = STAGES[0][1]
    for floor, label in STAGES:
        if affection >= floor:
            name = label
    return name


@dataclass
class Profile:
    device_id: str
    nickname: str = ""
    affection: int = 50
    stage: str = "心动"
    turn_count: int = 0
    style: dict[str, Any] = field(default_factory=dict)
    last_seen: str = ""


@dataclass
class MemoryHit:
    role: str
    text: str
    emotion: str
    created_at: str


class MemoryStore:
    """Inspectable long-term memory for 桃桃.

    Tables: profile / messages / durable facts / episode summaries.
    Retrieval is intentionally dependency-free: Chinese bigram overlap plus
    recency and importance, so it works on any SQLite build.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=4000")
        return conn

    def init(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS profiles (
                    device_id TEXT PRIMARY KEY,
                    nickname TEXT NOT NULL DEFAULT '',
                    affection INTEGER NOT NULL DEFAULT 50,
                    stage TEXT NOT NULL DEFAULT '心动',
                    turn_count INTEGER NOT NULL DEFAULT 0,
                    style TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_seen TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    emotion TEXT NOT NULL DEFAULT 'neutral',
                    intensity REAL NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_device
                    ON messages(device_id, id DESC);
                CREATE TABLE IF NOT EXISTS facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    value TEXT NOT NULL,
                    importance INTEGER NOT NULL DEFAULT 2,
                    confidence REAL NOT NULL DEFAULT 0.6,
                    hits INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(device_id, kind, value)
                );
                CREATE INDEX IF NOT EXISTS idx_facts_device
                    ON facts(device_id, importance DESC, updated_at DESC);
                CREATE TABLE IF NOT EXISTS episodes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    emotion TEXT NOT NULL DEFAULT 'neutral',
                    importance INTEGER NOT NULL DEFAULT 2,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_episodes_device
                    ON episodes(device_id, id DESC);
                """
            )
            # FTS is a bonus index; failures on exotic SQLite builds are fine.
            try:
                conn.executescript(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                        text, content='messages', content_rowid='id', tokenize='trigram'
                    );
                    CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
                        INSERT INTO messages_fts(rowid, text) VALUES (new.id, new.text);
                    END;
                    CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
                        INSERT INTO messages_fts(messages_fts, rowid, text) VALUES('delete', old.id, old.text);
                    END;
                    """
                )
            except sqlite3.Error:
                pass

    # ------------------------------------------------------------------ reads
    def _ensure_profile(self, conn: sqlite3.Connection, device_id: str) -> sqlite3.Row:
        now = _now()
        conn.execute(
            "INSERT OR IGNORE INTO profiles(device_id, created_at, updated_at, last_seen) "
            "VALUES(?,?,?,?)",
            (device_id, now, now, now),
        )
        return conn.execute("SELECT * FROM profiles WHERE device_id=?", (device_id,)).fetchone()

    def profile(self, device_id: str) -> Profile:
        with self._lock, self._connect() as conn:
            row = self._ensure_profile(conn, device_id)
            return self._row_profile(row)

    @staticmethod
    def _row_profile(row: sqlite3.Row) -> Profile:
        try:
            style = json.loads(row["style"] or "{}")
        except Exception:
            style = {}
        return Profile(
            device_id=row["device_id"],
            nickname=row["nickname"],
            affection=int(row["affection"]),
            stage=row["stage"] or stage_for(int(row["affection"])),
            turn_count=int(row["turn_count"]),
            style=style if isinstance(style, dict) else {},
            last_seen=row["last_seen"] or "",
        )

    def history(self, device_id: str, limit: int = 12) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT role, text, emotion FROM messages WHERE device_id=? "
                "ORDER BY id DESC LIMIT ?",
                (device_id, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def facts(self, device_id: str, limit: int = 24) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT kind, value, importance, confidence, hits FROM facts "
                "WHERE device_id=? ORDER BY importance DESC, hits DESC, updated_at DESC LIMIT ?",
                (device_id, limit),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            duplicate = False
            for kept in out:
                if kept["kind"] != item["kind"]:
                    continue
                a, b = kept["value"], item["value"]
                if a in b or b in a:
                    # keep the more specific phrasing
                    if len(b) > len(a):
                        kept.update(item)
                    duplicate = True
                    break
            if not duplicate:
                out.append(item)
        return out

    def episodes(self, device_id: str, limit: int = 4) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT summary FROM episodes WHERE device_id=? "
                "ORDER BY importance DESC, id DESC LIMIT ?",
                (device_id, limit),
            ).fetchall()
        return [r["summary"] for r in rows]

    # --------------------------------------------------------------- retrieval
    @staticmethod
    def _bigrams(text: str) -> list[str]:
        cleaned = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", " ", text or "")
        grams: list[str] = []
        seen = set()
        for clause in cleaned.split():
            if len(clause) == 1:
                continue
            for i in range(len(clause) - 1):
                g = clause[i:i + 2]
                if g in seen or any(ch in STOP for ch in g):
                    continue
                seen.add(g)
                grams.append(g)
        # known topics carry more meaning than random bigrams
        for topic in TOPICS:
            if topic in (text or "") and topic not in seen:
                grams.insert(0, topic)
                seen.add(topic)
        return grams[:26]

    def recall(self, device_id: str, query: str, limit: int = 4) -> list[MemoryHit]:
        grams = self._bigrams(query)
        if not grams:
            return []
        q = " ".join(f"LIKE ?" for _ in grams)
        score = " + ".join(f"(CASE WHEN text LIKE ? THEN 1 ELSE 0 END)" for _ in grams)
        like_args = [f"%{g}%" for g in grams]
        sql = (
            f"SELECT role, text, emotion, created_at, ({score}) AS score "
            "FROM messages WHERE device_id=? AND role='user' "
            f"AND ({q}) ORDER BY score DESC, id DESC LIMIT 40"
        )
        try:
            with self._connect() as conn:
                rows = conn.execute(sql, [*like_args, device_id, *like_args]).fetchall()
        except sqlite3.Error:
            return []
        hits = [MemoryHit(r["role"], r["text"], r["emotion"], r["created_at"]) for r in rows if r["score"] >= 2]
        # de-duplicate near-identical sentences
        out: list[MemoryHit] = []
        for hit in hits:
            if any(hit.text[:18] == prev.text[:18] for prev in out):
                continue
            out.append(hit)
            if len(out) >= limit:
                break
        return out

    # ------------------------------------------------------------- extraction
    @staticmethod
    def extract_facts(text: str) -> tuple[str | None, list[tuple[str, str, int, float]]]:
        text = text or ""
        nickname = None
        facts: list[tuple[str, str, int, float]] = []

        m = re.search(r"(?:以后|今后|从现在开始)?(?:都|就|可以)?叫我([^\s，。,.！!？?、]{1,8})", text)
        if not m:
            m = re.search(r"(?:我的名字|我名字)(?:是|叫)([^\s，。,.！!？?、]{1,8})", text)
        if m:
            nickname = m.group(1).strip()
            facts.append(("称呼", nickname, 5, 0.95))

        for pattern, kind in (
            (r"我(?:很|最|特别|超|挺)?喜欢([^，。,.！!？?\n]{1,28})", "喜欢"),
            (r"我(?:很|最|特别|超)?(?:不喜欢|讨厌|受不了)([^，。,.！!？?\n]{1,28})", "不喜欢"),
            (r"(?:我)?(?:最怕|害怕)([^，。,.！!？?\n]{1,24})", "害怕"),
        ):
            mm = re.search(pattern, text)
            if mm:
                value = mm.group(1).strip()
                if value and value not in {"你", "他", "她"}:
                    facts.append((kind, value, 3, 0.8))

        for pattern, kind, importance in (
            (r"我的?生日(?:是|在)?([^。！!？?\n]{1,24})", "生日", 5),
            (r"(?:我们)?(?:约定|说好|约好)([^。！!？?\n]{1,40})", "约定", 4),
            (r"(?:你要|帮我)?记住([^。！!？?\n]{1,40})", "约定", 4),
            (r"我(?:每天|总是|经常|习惯)([^。！!？?\n]{1,34})", "习惯", 3),
            (r"我在([^，。,.！!？?\n]{2,18})(?:上班|工作)", "工作", 3),
            (r"我养了([^，。,.！!？?\n]{1,16})", "宠物", 3),
        ):
            mm = re.search(pattern, text)
            if mm:
                facts.append((kind, mm.group(1).strip(), importance, 0.75))
        return nickname, facts

    # ---------------------------------------------------------------- writes
    def remember_exchange(
        self,
        device_id: str,
        user_text: str,
        reply: str,
        user_emotion: str,
        assistant_emotion: str,
        intensity: float,
        affection_delta: int,
        memory_updates: list[Any] | None = None,
        nickname_hint: str | None = None,
        comfort: str = "",
    ) -> int:
        now = _now()
        nickname, facts = self.extract_facts(user_text)
        if nickname_hint and not nickname:
            nickname = nickname_hint.strip()[:12] or None

        clean_updates: list[tuple[str, str, int, float]] = []
        for item in memory_updates or []:
            if isinstance(item, dict):
                kind = str(item.get("type") or item.get("kind") or "记忆")[:12]
                value = str(item.get("value") or "").strip()[:100]
                importance = int(item.get("importance") or 2)
                if value:
                    clean_updates.append((kind, value, max(1, min(5, importance)), 0.85))
            else:
                value = str(item).strip()[:100]
                if value:
                    clean_updates.append(("记忆", value, 2, 0.6))
        facts.extend(clean_updates)

        with self._lock, self._connect() as conn:
            row = self._ensure_profile(conn, device_id)
            affection = int(row["affection"])
            bonus = 1 if any(w in user_text for w in ("谢谢", "喜欢你", "想你", "抱抱", "晚安")) else 0
            if any(w in user_text for w in ("滚", "讨厌你", "别烦")):
                bonus -= 1
            delta = max(-3, min(3, int(affection_delta) + bonus))
            affection = max(0, min(100, affection + delta))

            style = self._update_style(row["style"], user_text, nickname or row["nickname"], user_emotion)
            conn.execute(
                "UPDATE profiles SET affection=?, stage=?, turn_count=turn_count+1, "
                "nickname=COALESCE(?, nickname), style=?, updated_at=?, last_seen=? "
                "WHERE device_id=?",
                (
                    affection,
                    stage_for(affection),
                    nickname,
                    json.dumps(style, ensure_ascii=False),
                    now,
                    now,
                    device_id,
                ),
            )
            full_reply = (comfort + " " + reply).strip() if comfort else reply
            conn.executemany(
                "INSERT INTO messages(device_id, role, text, emotion, intensity, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (
                    (device_id, "user", user_text, user_emotion, float(intensity), now),
                    (device_id, "assistant", full_reply, assistant_emotion, 0.0, now),
                ),
            )
            for kind, value, importance, confidence in facts:
                value = value.strip()[:100]
                if not value:
                    continue
                conn.execute(
                    "INSERT INTO facts(device_id, kind, value, importance, confidence, hits, "
                    "created_at, updated_at) VALUES(?,?,?,?,?,1,?,?) "
                    "ON CONFLICT(device_id, kind, value) DO UPDATE SET "
                    "hits=hits+1, importance=MAX(importance, excluded.importance), "
                    "confidence=MAX(confidence, excluded.confidence), updated_at=excluded.updated_at",
                    (device_id, kind, value, importance, confidence, now, now),
                )

            # A compact episode every dozen turns keeps old context alive
            # without replaying the whole transcript.
            if (int(row["turn_count"]) + 1) % 12 == 0:
                self._write_episode(conn, device_id, now)
            return affection

    def _update_style(self, raw: str, text: str, nickname: str, emotion: str) -> dict:
        try:
            style = json.loads(raw or "{}")
        except Exception:
            style = {}
        style.setdefault("topics", {})
        style.setdefault("rituals", [])
        style["address"] = nickname or style.get("address", "")
        style["last_emotion"] = emotion
        prev = float(style.get("avg_len") or 0)
        style["avg_len"] = round(prev * 0.8 + len(text) * 0.2, 1) if prev else len(text)
        for ritual in RITUALS:
            if ritual in text and ritual not in style["rituals"]:
                style["rituals"].append(ritual)
        style["rituals"] = style["rituals"][-8:]
        for topic in TOPICS:
            if topic in text:
                style["topics"][topic] = int(style["topics"].get(topic, 0)) + 1
        top = sorted(style["topics"].items(), key=lambda kv: kv[1], reverse=True)[:8]
        style["topics"] = dict(top)
        style["playful"] = int(style.get("playful", 0)) + (1 if any(w in text for w in ("哼", "略略", "坏蛋", "逗你")) else 0)
        return style

    def _write_episode(self, conn: sqlite3.Connection, device_id: str, now: str) -> None:
        rows = conn.execute(
            "SELECT role, text, emotion FROM messages WHERE device_id=? ORDER BY id DESC LIMIT 12",
            (device_id,),
        ).fetchall()
        if not rows:
            return
        bits = []
        for r in reversed(rows):
            who = "用户" if r["role"] == "user" else "桃桃"
            bits.append(f"{who}:{r['text'][:34]}")
        summary = "；".join(bits)[-260:]
        conn.execute(
            "INSERT INTO episodes(device_id, summary, emotion, importance, created_at) VALUES(?,?,?,?,?)",
            (device_id, summary, rows[0]["emotion"], 2, now),
        )

    def add_episode(self, device_id: str, summary: str, emotion: str = "neutral", importance: int = 3) -> None:
        with self._lock, self._connect() as conn:
            self._ensure_profile(conn, device_id)
            conn.execute(
                "INSERT INTO episodes(device_id, summary, emotion, importance, created_at) VALUES(?,?,?,?,?)",
                (device_id, summary[:400], emotion, importance, _now()),
            )

    def reset(self, device_id: str) -> None:
        with self._lock, self._connect() as conn:
            for table in ("messages", "facts", "episodes", "profiles"):
                conn.execute(f"DELETE FROM {table} WHERE device_id=?", (device_id,))

    # ------------------------------------------------------------------- dump
    def dump(self, device_id: str) -> dict:
        p = self.profile(device_id)
        with self._connect() as conn:
            counts = {
                "messages": conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE device_id=?", (device_id,)
                ).fetchone()[0],
                "facts": conn.execute(
                    "SELECT COUNT(*) FROM facts WHERE device_id=?", (device_id,)
                ).fetchone()[0],
                "episodes": conn.execute(
                    "SELECT COUNT(*) FROM episodes WHERE device_id=?", (device_id,)
                ).fetchone()[0],
            }
        return {
            "profile": {
                "device_id": p.device_id,
                "nickname": p.nickname,
                "affection": p.affection,
                "stage": p.stage,
                "turn_count": p.turn_count,
                "style": p.style,
                "last_seen": p.last_seen,
            },
            "counts": counts,
            "facts": [
                f"{f['kind']}: {f['value']}" for f in self.facts(device_id, 100)
            ],
            "episodes": self.episodes(device_id, 10),
            "recent_messages": self.history(device_id, 30),
        }

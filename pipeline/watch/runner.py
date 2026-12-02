"""감시 서버 본체 — 소스 스레드들이 새 항목·급변을 큐에 넣고, 처리 스레드 하나가 판정·발송한다.

스레드
    dart · wires · newsrooms · news   RSS 를 주기마다 읽어 새 항목을 큐에 넣는다
    prices                            대상 종목 시세 → 급변이면 큐에 넣는다
    screen                            대상 밖 새 항목을 60초마다 모아 Claude 로 거른다
    targets                           정해진 시각에 감시 대상을 다시 고른다
    commands                          텔레그램 명령(/watch — 감시 대상 보기)을 받는다
    (메인) 처리                        큐를 우선순위대로 꺼내 판정·발송한다

우선순위: 시세 급변 > 공식 발표 > 대상 갱신·재판정 > 일반 기사.
텔레그램 발송과 상태 변경은 처리 스레드만 한다 — 같은 종목 메시지를 두 스레드가
동시에 고치지 않게.

같은 종목 소식은 `WATCH_INCIDENT_MIN` 분 동안 한 메시지(incident)로 묶는다.
* 급변 알림이 먼저 나가면("원인 확인 중") 뒤에 온 발표·기사를 원인으로 붙이고 짧은 답글을 단다.
* 발표 알림 뒤의 급변·반대로 꺾임은 같은 메시지의 주가 줄만 고친다(알림음 없음).
* 기준의 두 배를 넘게 반대로 꺾일 때만 새 알림.

알리는 것(2026-12-02 노이즈 정리 — md파일/04 §6): 호재·악재 중 강도 2 이상(`worth`), 같은 종목에
12시간 안에 알린 것과 거의 같은 제목은 빼고, 원인 없는 급변은 종목마다 3시간에 한 번.
"""

from __future__ import annotations

import html
import itertools
import queue
import signal
import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timedelta, timezone

from ..analyze import claude
from ..config import (
    FEEDS,
    KST,
    WATCH_DART_RSS,
    WATCH_DART_SEC,
    WATCH_HOT_HOURS,
    WATCH_INCIDENT_MIN,
    WATCH_MIN_STRENGTH,
    WATCH_MOVE_COOLDOWN_MIN,
    WATCH_MOVE_STRONG_X,
    WATCH_NEWS_SEC,
    WATCH_NEWSROOM_SEC,
    WATCH_NEWSROOMS,
    WATCH_OUTSIDE_MIN_STRENGTH,
    WATCH_PRICE_IDLE_SEC,
    WATCH_PRICE_SEC,
    WATCH_QUICK_MAX_SEC,
    WATCH_QUICK_TIMEOUT_SEC,
    WATCH_REPEAT_HOURS,
    WATCH_SCREEN_BATCH,
    WATCH_SCREEN_MIN_IMPACT,
    WATCH_SCREEN_SEC,
    WATCH_STATE_DIR,
    WATCH_WIRE_FEEDS,
    WATCH_WIRE_SEC,
    telegram_chat_ids,
    telegram_token,
    watch_chat_ids,
)
from ..notify import telegram
from ..util import log
from ..util.dates import iso, parse_iso
from . import alerts, judge, prices, sources
from . import targets as targets_mod
from .http import Fetcher
from .state import State

MAX_AGE_MIN = 30           # 이보다 오래된 발표는 알리지 않는다(재시작·지연 뒤 몰아치기 방지)
CAUSE_LOOKBACK_MIN = 60    # 급변 원인을 찾는 범위
TARGET_RETRY_SEC = 600     # 대상 선정 재료를 못 읽었을 때 다시 해 보는 간격
PRIO_MOVE, PRIO_OFFICIAL, PRIO_CONTROL, PRIO_NEWS = 0, 1, 2, 3


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _same_title(a: str, b: str) -> bool:
    norm = lambda s: "".join(ch for ch in (s or "").lower() if ch.isalnum())  # noqa: E731
    return norm(a) == norm(b)


def _grams(text: str) -> set[str]:
    t = "".join(ch for ch in (text or "").lower() if ch.isalnum())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def similar(a: str, b: str) -> bool:
    """두 제목이 같은 소식인가 — 글자 두 개씩 겹침(짧은 쪽 기준) 60% 이상.

    11/30 캔델 '주가 58% 폭락' 세 매체 제목끼리 0.85~0.92, 엔비디아 '이사회 개편 검토' 두 제목 0.60,
    서로 다른 엔비디아 소식끼리는 0.54 이하였다.
    """
    ga, gb = _grams(a), _grams(b)
    if len(ga) < 4 or len(gb) < 4:
        return False
    return len(ga & gb) / min(len(ga), len(gb)) >= 0.6


def worth(verdict: dict | None, *, outside: bool = False) -> bool:
    """알릴 만한 판정인가 — 호재·악재(중립 아님), 강도 기준 이상, 중요한 새 사실."""
    if not verdict or verdict.get("direction") not in ("호재", "악재"):
        return False
    need = WATCH_OUTSIDE_MIN_STRENGTH if outside else WATCH_MIN_STRENGTH
    return ((verdict.get("strength") or 0) >= need and bool(verdict.get("important", True))
            and bool(verdict.get("new_fact", True)))


def parse_command(text: str) -> str | None:
    """텔레그램 메시지 → 명령. 그룹에서는 `/watch@봇이름` 으로 온다."""
    words = (text or "").strip().split()
    if not words:
        return None
    head = words[0].lower().split("@")[0]
    if head in ("/watch", "/targets", "/list", "감시", "대상", "감시대상", "목록"):
        return "watch"
    if head in ("/start", "/help", "도움말"):
        return "help"
    return None


HELP_TEXT = ("명령\n/watch — 지금 속보 감시 대상 보기 (‘감시’라고만 보내도 됩니다)\n\n"
             "알림은 주가를 움직일 호재·악재(강도 중 이상)와 큰 시세 급변만 옵니다. "
             "강도 '강'과 급변만 알림음이 울립니다.")


def _release(item: dict | None) -> dict | None:
    if not item:
        return None
    meta = item.get("meta") or {}
    return {
        "title": item.get("title", ""), "url": item.get("url", ""),
        "source": item.get("source", ""), "official": bool(item.get("official")),
        "sourceName": meta.get("sourceName") or ("DART 공시" if item.get("source") == "dart" else ""),
        "publishedAt": iso(item["publishedAt"]) if item.get("publishedAt") else None,
        "seenAt": iso(item["seenAt"]) if item.get("seenAt") else None,
    }


def describe(item: dict) -> str:
    """판정 프롬프트에 넣는 한 줄."""
    meta = item.get("meta") or {}
    if item.get("source") == "dart":
        kind = f"공시({meta.get('cls', '')})"
    elif item.get("official"):
        kind = f"공식 발표({meta.get('sourceName') or item.get('source')})"
    else:
        kind = f"기사({meta.get('sourceName') or item.get('source')})"
    at = item.get("publishedAt")
    when = at.astimezone(KST).strftime("%H:%M") if at else ""
    summary = (item.get("summary") or "")[:160]
    return f"[{kind}] {when} {item.get('title', '')}" + (f" — {summary}" if summary else "")


class TelegramSender:
    """텔레그램 발송. `dry_run` 이면 콘솔에만 찍는다."""

    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self._fake = itertools.count(1)

    def post(self, text: str, *, silent: bool = False, reply_to: dict | None = None) -> dict:
        if self.dry_run:
            log.info(f"[dry-run] 알림{' (무음)' if silent else ''}\n{text}\n")
            return {"dry": next(self._fake)}
        return telegram.post(text, silent=silent, reply_to=reply_to)

    def edit(self, ids: dict, text: str) -> bool:
        if self.dry_run:
            log.info(f"[dry-run] 고침\n{text}\n")
            return True
        return telegram.edit(ids, text)

    def reply(self, chat_id: str, text: str) -> None:
        """명령에 대한 답 — 물어본 대화 한 곳에만."""
        if self.dry_run:
            log.info(f"[dry-run] 답 → {chat_id}\n{text}\n")
            return
        telegram.post(text, chat_ids=[chat_id])


class Watcher:
    def __init__(self, *, dry_run: bool = False, state_path=None, fetcher=None, sender=None):
        self.state = State(state_path or (WATCH_STATE_DIR / "state.json"))
        self.fetcher = fetcher or Fetcher()
        self.sender = sender or TelegramSender(dry_run)
        self.budget = judge.Budget(self.state)
        self.detector = prices.MoveDetector()
        self.queue: queue.PriorityQueue = queue.PriorityQueue()
        self._seq = itertools.count()
        self.stop = threading.Event()
        self.recent: deque = deque(maxlen=4000)
        self.quotes: dict[str, prices.Quote] = {}
        self.screen_buf: list[dict] = []
        self.target_news: dict[str, list[dict]] = {}
        self._buf_lock = threading.Lock()
        self._next_target_try = 0.0
        self._hot_count = -1
        self.matcher = sources.Matcher([])
        self.rebuild_matcher()
        # 즉시 판정 호출을 돌리는 곳 — 처리 스레드는 5초만 기다리고, 늦은 답은 큐("late")로 받는다.
        self._judges = ThreadPoolExecutor(max_workers=3, thread_name_prefix="watch-judge")
        self._move_alerted: dict[str, float] = {}    # 종목 → 마지막 급변 알림(monotonic)
        self._update_offset: int | None = None
        self._conflict_logged = False

    # ------------------------------------------------------------------ 공용
    def put(self, priority: int, kind: str, payload) -> None:
        self.queue.put((priority, next(self._seq), kind, payload))

    def target(self, key: str) -> dict | None:
        for t in self.state.active_targets():
            if sources.key_of(t) == key:
                return t
        return None

    def rebuild_matcher(self) -> None:
        active = self.state.active_targets()
        self.matcher = sources.Matcher(active)
        self._hot_count = len(active)

    # ------------------------------------------------------------------ 소스
    def poll_dart(self):
        body = self.fetcher.get(WATCH_DART_RSS)
        if body:
            self.ingest("dart", sources.parse_dart(body))

    def poll_wires(self):
        for key, feed in WATCH_WIRE_FEEDS.items():
            body = self.fetcher.get(feed["url"])
            if body:
                items = sources.parse_feed(body, source=key, official=True, market="US")
                for item in items:
                    item["meta"]["sourceName"] = feed["name"]
                self.ingest(key, items)

    def poll_newsrooms(self):
        for ticker, url in WATCH_NEWSROOMS.items():
            body = self.fetcher.get(url)
            if body:
                source = f"newsroom:{ticker}"
                items = sources.parse_feed(body, source=source, official=True, market="US", limit=30)
                for item in items:
                    item["meta"].update(ticker=ticker, sourceName=f"{ticker} 뉴스룸")
                self.ingest(source, items)

    def poll_news(self):
        for key, feed in FEEDS.items():
            if self.stop.is_set():
                return
            body = self.fetcher.get(feed["url"])
            if body:
                items = sources.parse_feed(body, source=key, official=False,
                                           market=feed["market"], limit=40)
                for item in items:
                    item["meta"]["sourceName"] = feed["name"]
                self.ingest(key, items)

    def ingest(self, source: str, items: list[dict]) -> None:
        if not items:
            return
        seeding = not self.state.known_source(source)
        new = self.state.mark_seen(source, [it["id"] for it in items])
        if seeding:
            log.info(f"watch: {source} 첫 확인 — 지금 있는 {len(items)}건은 지난 것으로 둡니다")
            return
        seen_at = _now()
        for item in items:
            if item["id"] in new:
                item["seenAt"] = seen_at
                self.put(PRIO_OFFICIAL if item["official"] else PRIO_NEWS, "item", item)

    def poll_prices(self) -> float:
        active = self.state.active_targets()
        got: dict[str, prices.Quote] = {}
        kr = [t["code"] for t in active if t["market"] == "KR"]
        us = [t["code"] for t in active if t["market"] == "US"]
        if kr:
            got.update({f"KR:{c}": q for c, q in prices.fetch_kr(self.fetcher, kr).items()})
        if us:
            with self.state.lock:
                known = dict(self.state.reuters)
            fetched = prices.fetch_us(self.fetcher, us, known)
            with self.state.lock:
                if known != self.state.reuters:
                    self.state.reuters.update(known)
                    self.state.dirty = True
            got.update({f"US:{c}": q for c, q in fetched.items()})
        now = time.time()
        live = False
        for key, quote in got.items():
            self.quotes[key] = quote
            if quote.session == "closed":
                continue
            live = True
            move = self.detector.update(key, quote.price, now, quote.session)
            if move:
                self.put(PRIO_MOVE, "move", (move, quote))
        return WATCH_PRICE_SEC if live else WATCH_PRICE_IDLE_SEC

    def tick_targets(self):
        if time.monotonic() < self._next_target_try:
            return
        if not targets_mod.due(_now(), parse_iso(self.state.targets_at)):
            return
        self._next_target_try = time.monotonic() + TARGET_RETRY_SEC
        result = targets_mod.select(self.fetcher, self.state, self.budget)
        if result:
            self.put(PRIO_CONTROL, "targets", result)

    def poll_commands(self) -> float:
        """텔레그램 명령을 받는다(롱 폴링 25초). 등록된 대화에서 온 최근 2분 안 메시지만."""
        got = telegram.updates(self._update_offset, timeout=25)
        if got is None:
            return 30
        if got == "conflict":
            if not self._conflict_logged:
                log.warn("watch: 다른 곳에서 같은 봇의 메시지를 받고 있습니다(telegram-whoami 등) — 잠시 뒤 다시")
                self._conflict_logged = True
            return 60
        self._conflict_logged = False
        allowed = set(watch_chat_ids()) | set(telegram_chat_ids())
        now = time.time()
        for upd in got:
            self._update_offset = max(self._update_offset or 0, int(upd.get("update_id", 0)) + 1)
            msg = upd.get("message") or {}
            chat = str((msg.get("chat") or {}).get("id") or "")
            command = parse_command(msg.get("text") or "")
            if not chat or not command or now - (msg.get("date") or 0) > 120:
                continue                    # 서버가 꺼져 있던 동안 쌓인 명령은 답하지 않는다
            if chat not in allowed:
                log.info(f"watch: 등록 안 된 대화 chat_id={chat} 의 명령 — 답하지 않습니다")
                continue
            self.put(PRIO_CONTROL, "command", (chat, command))
        return 0

    # ------------------------------------------------------------------ 대상 밖 거르기
    def screen_once(self):
        with self._buf_lock:
            batch = self.screen_buf[:WATCH_SCREEN_BATCH]
            del self.screen_buf[:len(batch)]
            overflow = len(self.screen_buf) - WATCH_SCREEN_BATCH * 3
            if overflow > 0:            # 밀리면 오래된 것부터 버린다 — 늦은 속보는 속보가 아니다
                del self.screen_buf[:overflow]
                log.warn(f"watch: 선별 대기가 밀려 {overflow}건을 버렸습니다")
        if not batch or not claude.available():
            return                     # 키가 없으면 대상 밖 소식은 거를 방법이 없다(시작 때 알렸다)
        if not self.budget.allow("screen"):
            log.info(f"watch: 오늘 상한이라 {len(batch)}건 선별을 건너뜁니다")
            return
        numbered = "\n".join(f"{i + 1}. {describe(it)}" for i, it in enumerate(batch))
        rows = judge.screen(numbered, self.recent_alert_lines(hours=6))
        best: dict[str, tuple[dict, dict]] = {}
        for row in rows:
            n = row.get("n")
            if not isinstance(n, int) or not 1 <= n <= len(batch):
                continue
            if not row.get("fact") or (row.get("impact") or 0) < WATCH_SCREEN_MIN_IMPACT:
                continue
            item = batch[n - 1]
            comps = [c for c in row.get("companies") or [] if c.get("market") in ("KR", "US")]
            key = (f"{comps[0]['market']}:{comps[0].get('code') or comps[0].get('name')}"
                   if comps else f"MKT:{item['id']}")
            if key not in best or row["impact"] > best[key][1]["impact"]:
                best[key] = (item, row)
        for item, row in best.values():
            hit = self._target_of(row.get("companies") or [])
            if hit:
                self.put(PRIO_OFFICIAL, "target_item", (hit, item))
                continue
            if not self.budget.allow("confirm"):
                log.info("watch: 오늘 확인 상한 — 대상 밖 속보를 더 확인하지 않습니다")
                break
            self.budget.note_confirm()
            verdict = judge.confirm(self.confirm_context(item, row))
            if verdict and verdict.get("send"):
                self.put(PRIO_OFFICIAL, "alert", (item, verdict))

    def _target_of(self, companies: list[dict]) -> dict | None:
        for c in companies:
            t = self.target(f"{c.get('market')}:{(c.get('code') or '').upper()}")
            if t:
                return t
        return None

    def confirm_context(self, item: dict, row: dict) -> str:
        comps = ", ".join(f"{c.get('name')}({c.get('market')}:{c.get('code')})"
                          for c in row.get("companies") or [])
        lines = [f"소식: {describe(item)}", f"1차 선별: 영향 {row.get('impact')}, "
                 f"{row.get('direction')}, 관련 종목 {comps or '(시장 전체)'}"]
        if item.get("url"):
            lines.append(f"원문: {item['url']}")
        recent = self.recent_alert_lines(hours=12)
        if recent:
            lines.append(f"[이미 알린 소식]\n{recent}")
        return "\n".join(lines)

    def repeated(self, key: str, *titles: str) -> bool:
        """같은 종목(시장 전체 소식끼리는 서로)에 `WATCH_REPEAT_HOURS` 안에 거의 같은 제목을 알렸나."""
        cutoff = _now() - timedelta(hours=WATCH_REPEAT_HOURS)
        market_wide = key.startswith("MKT:")
        titles = tuple(t for t in titles if t)
        for a in self.state.alerts:
            if (parse_iso(a.get("at")) or cutoff) <= cutoff or not a.get("title"):
                continue
            same = (a.get("market") == "MKT") if market_wide else \
                (f"{a.get('market')}:{a.get('code')}" == key)
            if same and any(similar(a["title"], t) for t in titles):
                return True
        return False

    def recent_alert_lines(self, hours: float) -> str:
        cutoff = _now() - timedelta(hours=hours)
        rows = [a for a in self.state.alerts if (parse_iso(a.get("at")) or cutoff) > cutoff]
        return "\n".join(f"- {a.get('name', '')}: {a.get('title', '')}" for a in rows[-30:])

    # ------------------------------------------------------------------ 처리
    def handle(self, kind: str, payload) -> None:
        if kind == "item":
            self.on_item(payload)
        elif kind == "move":
            self.on_move(*payload)
        elif kind == "target_item":
            target, item = payload
            self.target_news.setdefault(sources.key_of(target), []).append(item)
        elif kind == "alert":
            self.on_alert(*payload)
        elif kind == "targets":
            self.on_targets(*payload)
        elif kind == "rejudge":
            self.on_rejudge(payload)
        elif kind == "late":
            self.on_late(*payload)
        elif kind == "command":
            self.on_command(*payload)

    def on_item(self, item: dict) -> None:
        self.recent.append(item)
        published = item.get("publishedAt")
        if published and _now() - published > timedelta(minutes=MAX_AGE_MIN):
            return
        matched = self.matcher.match(item)
        if matched:
            for target in matched[:2]:
                if item["official"]:
                    self.on_release(target, item)
                else:
                    self.target_news.setdefault(sources.key_of(target), []).append(item)
            return
        if self._screenable(item):
            with self._buf_lock:
                self.screen_buf.append(item)

    @staticmethod
    def _screenable(item: dict) -> bool:
        source = item.get("source", "")
        if source == "dart":
            return sources.dart_listed(item) and \
                sources.dart_material((item.get("meta") or {}).get("report", ""))
        if source in WATCH_WIRE_FEEDS:
            return bool(sources.wire_tickers(item))
        return True

    def on_release(self, target: dict, item: dict) -> None:
        """대상 종목의 공식 발표·공시 — 가장 빠른 경로."""
        key = sources.key_of(target)
        if item.get("source") == "dart" and                 sources.dart_routine((item.get("meta") or {}).get("report", "")):
            return                       # 임원 지분 변동 같은 서식 보고 — 판정할 것도 없다
        inc = self.state.incidents.get(key)
        if inc and inc.get("release") and _same_title(inc["release"]["title"], item["title"]):
            return
        verdict, late = self.quick(target, [item], inc, late=("release", key, item))
        if late:
            # 판정이 5초를 넘겼다. 확실한 발표는 '판정 중'으로 먼저 보내고 답이 오면 고친다.
            # 애매한 발표는 답을 보고 그때 알릴지 정한다(on_late).
            if sources.strong_release(item):
                self.deliver(target, item, None, inc, pending=True, rejudge=False)
            return
        if verdict is None:
            if not sources.strong_release(item):
                return
            self.deliver(target, item, None, inc, pending=True)
            return
        if not worth(verdict):
            log.info(f"watch: {target.get('name')} 발표 — 알릴 만하지 않음"
                     f"({verdict['direction']} {verdict['strength']}): {item['title'][:60]}")
            return
        self.deliver(target, item, verdict, inc)

    def flush_target_news(self) -> None:
        """대상 종목 기사 — 종목마다 모아서 한 번에 판정한다(같은 소식 여러 매체)."""
        for key in list(self.target_news)[:3]:
            items = self.target_news.pop(key)
            target = self.target(key)
            if not target:
                continue
            items.sort(key=lambda it: FEEDS.get(it.get("source"), {}).get("weight", 0.5),
                       reverse=True)
            inc = self.state.incidents.get(key)
            verdict, _late = self.quick(target, items[:6], inc, late=("news", key, items[:6]))
            if not worth(verdict):
                continue
            self.deliver(target, items[0], verdict, inc)

    def deliver(self, target: dict, item: dict, verdict: dict | None, inc: dict | None,
                *, pending: bool = False, rejudge: bool = True) -> None:
        """`rejudge=False` 는 늦은 판정이 이미 오고 있을 때 — 같은 소식을 두 번 판정하지 않는다."""
        if inc and inc.get("move") and not inc.get("release"):
            # 급변 알림이 먼저 나갔다 — 원인을 붙이고 짧은 답글로 알린다.
            inc.update(release=_release(item), verdict=verdict, pending=pending,
                       updatedAt=iso(_now()))
            self.edit(inc)
            label = (verdict or {}).get("title_ko") or item.get("title", "")
            self.sender.post(f"{alerts.head(inc)} 원인 확인 — {html.escape(label[:120], quote=False)}",
                             silent=True, reply_to=inc.get("messages"))
            return
        key = sources.key_of(target)
        if verdict and self.repeated(key, verdict.get("title_ko", ""), item.get("title", "")):
            log.info(f"watch: {target.get('name')} — 이미 알린 소식과 같아 보내지 않음: "
                     f"{(verdict.get('title_ko') or item.get('title', ''))[:60]}")
            return
        inc = self.open_incident(target, release=_release(item), verdict=verdict, pending=pending)
        self.post(inc)
        if pending and rejudge:
            self.put(PRIO_CONTROL, "rejudge", inc["key"])

    def on_move(self, move: prices.Move, quote: prices.Quote) -> None:
        target = self.target(move.key)
        if not target:
            return
        data = {"direction": move.direction, "pct": round(move.pct, 2), "window": move.window,
                "price": move.price, "session": move.session, "currency": quote.currency,
                "dayPct": quote.day_pct}
        strong = move.ratio >= WATCH_MOVE_STRONG_X
        inc = self.state.incidents.get(move.key)
        if inc and (move.kind != "reverse" or not strong):
            # 열린 알림이 있으면 주가 줄만 고친다 — 급등↔급락을 오갈 때마다 새 알림이 되던 것(12/1 서진시스템)
            inc.update(move=data, updatedAt=iso(_now()))
            self.edit(inc)
            return
        if not inc and move.kind != "new" and not strong:
            return                       # 알림이 닫힌 뒤 이어지는 움직임
        last = self._move_alerted.get(move.key)
        if last is not None and time.monotonic() - last < WATCH_MOVE_COOLDOWN_MIN * 60 and not strong:
            log.info(f"watch: {target.get('name')} 급변 {move.pct:+.1f}%({move.window}) — "
                     f"{WATCH_MOVE_COOLDOWN_MIN}분 안에 이미 알려 넘어갑니다")
            return
        cause = self.find_cause(target)
        verdict, late = (self.quick(target, [cause], None, move=data, late=("move", move.key, cause))
                         if cause else (None, False))
        if verdict and not worth(verdict):
            cause, verdict = None, None  # 찾은 기사는 이 움직임의 원인이 아니다 — '원인 확인 중'으로
        inc = self.open_incident(target, move=data, release=_release(cause), verdict=verdict,
                                 pending=late)
        self.post(inc, sound=True)
        self._move_alerted[move.key] = time.monotonic()

    def find_cause(self, target: dict) -> dict | None:
        matcher = sources.Matcher([target])
        cutoff = _now() - timedelta(minutes=CAUSE_LOOKBACK_MIN)
        hits = [it for it in reversed(self.recent)
                if (it.get("seenAt") or cutoff) >= cutoff and matcher.match(it)]
        hits.sort(key=lambda it: not it.get("official"))
        return hits[0] if hits else None

    def on_alert(self, item: dict, verdict: dict) -> None:
        """대상 밖 속보(Opus 확인 통과). 보유 종목이 아닐 가능성이 커서 강도 3만 알린다."""
        if not worth(verdict, outside=True):
            log.info(f"watch: 대상 밖 — 강도 {verdict.get('strength')}·{verdict.get('direction')}라 "
                     f"보내지 않음: {(verdict.get('title_ko') or item.get('title', ''))[:60]}")
            return
        comps = [c for c in verdict.get("companies") or [] if c.get("market") in ("KR", "US")]
        main = next((c for c in comps if (c.get("code") or "").strip()), None)
        if main:
            code = main["code"].strip().upper()
            target = {"market": main["market"], "code": code, "name": main.get("name") or code,
                      "reason": "대상 밖 속보 — 24시간 감시", "kind": "이슈",
                      "aliases": [main["name"]] if main.get("name") else []}
            if self.state.add_hot(target, WATCH_HOT_HOURS, _now()):
                self.rebuild_matcher()
            inc = self.state.incidents.get(sources.key_of(target))
            if inc and inc.get("release") and _same_title(inc["release"]["title"], item["title"]):
                return
        else:
            target = {"market": "MKT", "code": item["id"][-8:], "name": "시장 전체"}
            inc = None
        self.deliver(target, item, verdict, inc)

    def on_targets(self, picked: list[dict], auto: bool) -> None:
        """대상 목록은 텔레그램으로 보내지 않는다(하루 세 번 와서 시끄러웠다, 12/2) — /watch 로 본다."""
        self.state.set_targets(picked, _now(), auto=auto)
        self.rebuild_matcher()
        log.info(f"watch: 감시 대상 {len(picked)}개({'규칙' if auto else 'AI'} 선정) — "
                 + ", ".join(t.get("name") or t["code"] for t in picked))

    def on_command(self, chat_id: str, command: str) -> None:
        if command == "help":
            self.sender.reply(chat_id, HELP_TEXT)
            return
        now = _now()
        with self.state.lock:
            picked = list(self.state.targets)
            at = parse_iso(self.state.targets_at)
            auto = self.state.targets_auto
            keys = {sources.key_of(t) for t in picked}
            hot = [t for t in self.state.active_targets(now) if sources.key_of(t) not in keys]
        when = at.astimezone(KST).strftime("%m/%d %H:%M") if at else ""
        nxt = targets_mod.next_slot(now).astimezone(KST).strftime("%H:%M")
        self.sender.reply(chat_id, alerts.render_targets(picked, when, auto=auto, hot=hot,
                                                         next_at=nxt))

    def on_rejudge(self, key: str) -> None:
        inc = self.state.incidents.get(key)
        if not inc or not inc.get("pending") or not self.budget.allow("quick"):
            return
        target = self.target(key) or inc
        release = inc.get("release") or {}
        item = {"title": release.get("title", ""), "summary": "", "source": release.get("source"),
                "official": release.get("official"), "meta": {"sourceName": release.get("sourceName")},
                "publishedAt": parse_iso(release.get("publishedAt"))}
        verdict = judge.quick(self.quick_context(target, [item], None, inc.get("move")), timeout=25)
        if verdict:
            inc.update(verdict=verdict, pending=False, updatedAt=iso(_now()))
            self.edit(inc)

    # ------------------------------------------------------------------ 판정·발송
    def quick(self, target: dict, items: list[dict], inc: dict | None,
              move: dict | None = None, *, late: tuple | None = None) -> tuple[dict | None, bool]:
        """즉시 판정 → (판정, 늦음).

        `WATCH_QUICK_TIMEOUT_SEC` 안에 답이 오면 (판정, False). 넘기면 (None, True) 를 돌려주되
        호출은 버리지 않는다 — 답이 오면 `late=(종류, 종목 키, 소식)` 와 함께 큐("late")에 넣어
        on_late 가 마저 처리한다. Opus 는 2~8초라(11/29 실측) 끊고 다시 부르면 비용이 두 배다.
        """
        if not self.budget.allow("quick"):
            return None, False
        started = time.monotonic()
        name = target.get("name")
        future = self._judges.submit(judge.quick, self.quick_context(target, items, inc, move),
                                     timeout=WATCH_QUICK_MAX_SEC)
        try:
            verdict = future.result(timeout=WATCH_QUICK_TIMEOUT_SEC)
        except FutureTimeout:
            if late is None:
                return None, False
            log.info(f"watch: 즉시 판정 {name} — {WATCH_QUICK_TIMEOUT_SEC}초 넘어 답을 기다립니다")
            future.add_done_callback(
                lambda f: self.put(PRIO_CONTROL, "late", (*late, f, started)))
            return None, True
        except Exception as exc:              # judge.quick 은 실패를 None 으로 주지만 혹시 몰라
            log.warn(f"watch: 즉시 판정 오류: {exc}")
            verdict = None
        log.info(f"watch: 즉시 판정 {name} → "
                 f"{verdict['direction'] if verdict else '실패'} ({time.monotonic() - started:.1f}초)")
        return verdict, False

    def on_late(self, what: str, key: str, extra, future, started: float) -> None:
        """5초를 넘겨 온 즉시 판정. what: release(대상 발표) · news(대상 기사 묶음) · move(급변 원인)."""
        try:
            verdict = future.result(timeout=0)
        except Exception:
            verdict = None
        log.info(f"watch: 늦은 판정 {key} → {verdict['direction'] if verdict else '실패'} "
                 f"({time.monotonic() - started:.1f}초)")
        inc = self.state.incidents.get(key)
        item = extra[0] if what == "news" else extra
        if inc and inc.get("pending") and inc.get("release") and item \
                and _same_title(inc["release"]["title"], item.get("title", "")):
            # '판정 중'으로 먼저 나간 알림 — 판정을 채운다(실패면 한 번 더 부른다).
            if verdict and inc.get("move") and not worth(verdict):
                # 급변에 붙인 기사가 원인이 아니었다 — '원인 확인 중'으로 되돌린다
                inc.update(release=None, verdict=None, pending=False, updatedAt=iso(_now()))
                self.edit(inc)
            elif verdict:
                inc.update(verdict=verdict, pending=False, updatedAt=iso(_now()))
                self.edit(inc)
            else:
                self.put(PRIO_CONTROL, "rejudge", key)
            return
        if what == "move" or not worth(verdict):
            return
        target = self.target(key)
        if target:
            self.deliver(target, item, verdict, inc)

    def quick_context(self, target: dict, items: list[dict], inc: dict | None,
                      move: dict | None) -> str:
        lines = [f"회사: {target.get('name')} ({target.get('market')}:{target.get('code')})"]
        if target.get("reason"):
            lines.append(f"감시 이유: {target['reason']}")
        main = items[0]
        lines.append(f"소식: {describe(main)}")
        if main.get("publishedAt"):
            lines.append(f"발표 시각: {main['publishedAt'].astimezone(KST):%H:%M:%S} KST")
        if len(items) > 1:
            lines.append("같은 종목 다른 기사:\n" + "\n".join(f"- {describe(it)}" for it in items[1:6]))
        quote = self.quotes.get(sources.key_of(target)) if target.get("market") in ("KR", "US") else None
        if move:
            lines.append(f"주가: {move['window']} 새 {move['pct']:+.1f}% "
                         f"({move['session']}, 당일 {move.get('dayPct')}%)")
        elif quote and quote.session != "closed" and quote.price:
            lines.append(f"현재 주가: {quote.session} {quote.price} (당일 {quote.day_pct}%)")
        told = []
        if inc and inc.get("verdict"):
            told.append(inc["verdict"].get("title_ko") or "")
        elif inc and inc.get("release"):
            told.append(inc["release"].get("title", ""))
        key = sources.key_of(target)
        cutoff = _now() - timedelta(hours=24)
        told += [a.get("title", "") for a in self.state.alerts
                 if f"{a.get('market')}:{a.get('code')}" == key
                 and (parse_iso(a.get("at")) or cutoff) > cutoff]
        told = [t for t in dict.fromkeys(told) if t]
        lines.append("이미 알린 내용: " + (" / ".join(told[-5:]) if told else "(없음)"))
        return "\n".join(lines)

    def open_incident(self, target: dict, **fields) -> dict:
        key = sources.key_of(target)
        quote = self.quotes.get(key)
        now = iso(_now())
        reason = target.get("reason")
        inc = {
            "key": key, "market": target["market"], "code": target.get("code", ""),
            "name": target.get("name") or target.get("code", ""),
            "reason": f"{reason} — 감시 대상" if reason and target["market"] in ("KR", "US") else None,
            "openedAt": now, "updatedAt": now, "messages": {},
            "verdict": None, "pending": False, "release": None, "move": None,
            "quote": ({"price": quote.price, "dayPct": quote.day_pct, "session": quote.session,
                       "currency": quote.currency}
                      if quote and quote.session != "closed" and quote.price else None),
        }
        inc.update(fields)
        return inc

    def post(self, inc: dict, *, sound: bool = False) -> None:
        verdict = inc.get("verdict") or {}
        # 강도 '강'·급변·'판정 중'(핵심어 발표)만 알림음. 강도 '중'은 무음.
        silent = not sound and bool(verdict) and (verdict.get("strength") or 0) < 3
        inc["messages"] = self.sender.post(alerts.render(inc), silent=silent)
        with self.state.lock:
            self.state.incidents[inc["key"]] = inc
            self.state.alerts.append({
                "at": iso(_now()), "market": inc["market"], "code": inc.get("code"),
                "name": inc.get("name"), "direction": verdict.get("direction") or
                ("급등" if (inc.get("move") or {}).get("direction") == "up" else
                 "급락" if inc.get("move") else ""),
                "title": verdict.get("title_ko") or (inc.get("release") or {}).get("title", ""),
                "strength": verdict.get("strength"),
            })
            self.state.dirty = True

    def edit(self, inc: dict) -> None:
        if inc.get("messages"):
            self.sender.edit(inc["messages"], alerts.render(inc))
        with self.state.lock:
            self.state.incidents[inc["key"]] = inc
            self.state.dirty = True

    # ------------------------------------------------------------------ 돌리기
    def housekeeping(self) -> None:
        self.state.prune(_now(), WATCH_INCIDENT_MIN)
        if len(self.state.active_targets()) != self._hot_count:
            self.rebuild_matcher()
        self.budget.sync()
        if self.state.dirty:
            self.state.save()

    def _loop(self, name: str, fn, every: float):
        while not self.stop.is_set():
            try:
                wait = fn()
            except Exception as exc:          # 한 소스가 죽어도 나머지는 계속 돈다
                log.warn(f"watch[{name}] 오류: {exc}\n{traceback.format_exc(limit=3)}")
                wait = None
            self.stop.wait(wait if isinstance(wait, (int, float)) else every)

    def process_forever(self) -> None:
        last_flush = last_house = time.monotonic()
        while not self.stop.is_set():
            try:
                _, _, kind, payload = self.queue.get(timeout=0.5)
            except queue.Empty:
                kind = None
            if kind:
                try:
                    self.handle(kind, payload)
                except Exception as exc:
                    log.warn(f"watch: 처리 오류 ({kind}): {exc}\n{traceback.format_exc(limit=4)}")
            now = time.monotonic()
            if now - last_flush >= 8:
                last_flush = now
                try:
                    self.flush_target_news()
                except Exception as exc:
                    log.warn(f"watch: 대상 기사 판정 오류: {exc}")
            if now - last_house >= 15:
                last_house = now
                try:
                    self.housekeeping()
                except Exception as exc:
                    log.warn(f"watch: 정리 오류: {exc}")

    def run(self) -> int:
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, lambda *_: self.stop.set())
            except (ValueError, OSError):
                pass
        log.step("속보 감시 시작")
        log.info(f"  Claude: {'켜짐' if claude.available() else '없음 — 규칙 알림만'} · "
                 f"텔레그램 수신자 {len(watch_chat_ids())}명 · 상태 {self.state.path}")
        loops = [
            ("dart", self.poll_dart, WATCH_DART_SEC),
            ("wires", self.poll_wires, WATCH_WIRE_SEC),
            ("newsrooms", self.poll_newsrooms, WATCH_NEWSROOM_SEC),
            ("news", self.poll_news, WATCH_NEWS_SEC),
            ("prices", self.poll_prices, 5),
            ("screen", self.screen_once, WATCH_SCREEN_SEC),
            ("targets", self.tick_targets, 30),
        ]
        if not getattr(self.sender, "dry_run", False) and telegram_token():
            # dry-run 에서 받으면 서버가 받을 명령을 가로챈다
            telegram.set_commands([("watch", "속보 감시 대상 보기")])
            loops.append(("commands", self.poll_commands, 5))
        for name, fn, every in loops:
            threading.Thread(target=self._loop, args=(name, fn, every),
                             name=f"watch-{name}", daemon=True).start()
        self.process_forever()
        self._judges.shutdown(wait=False, cancel_futures=True)
        self.state.save()
        log.info(f"속보 감시 끝 · {claude.stats()}")
        return 0


# --------------------------------------------------------------------------
# 점검 — 서버에 깔고 나서 소스가 다 살아 있는지 한 번 본다 (`watch --once`)
# --------------------------------------------------------------------------


def smoke(fetcher: Fetcher | None = None) -> int:
    fetcher = fetcher or Fetcher()
    ok = True

    def report(name: str, items: list[dict] | None):
        if not items:
            log.warn(f"  ✗ {name}: 못 읽음")
            return False
        newest = max((it["publishedAt"] for it in items if it.get("publishedAt")), default=None)
        when = newest.astimezone(KST).strftime("%m/%d %H:%M") if newest else "시각 없음"
        log.ok(f"  {name}: {len(items)}건, 최신 {when} — {items[0]['title'][:50]}")
        return True

    log.step("속보 감시 점검")
    body = fetcher.get(WATCH_DART_RSS, fresh_only=False)
    dart = sources.parse_dart(body) if body else None
    if body and not dart and b"<channel>" in body:
        # todayRSS 는 '오늘' 공시만 준다 — 주말·휴일과 이른 아침엔 정상인 빈 피드라 실패로 치지 않는다.
        log.info("  DART 공시: 오늘 공시 없음 (주말·휴일·이른 아침이면 정상)")
    else:
        ok &= report("DART 공시", dart)
    for key, feed in WATCH_WIRE_FEEDS.items():
        body = fetcher.get(feed["url"], fresh_only=False)
        report(feed["name"], sources.parse_feed(body, source=key, official=True) if body else None)
    for ticker, url in WATCH_NEWSROOMS.items():
        body = fetcher.get(url, fresh_only=False)
        report(f"{ticker} 뉴스룸", sources.parse_feed(body, source=ticker, official=True) if body else None)
    live = sum(1 for feed in FEEDS.values() if fetcher.get(feed["url"], fresh_only=False))
    log.info(f"  일반 뉴스 피드: {live}/{len(FEEDS)} 살아 있음")

    kr = prices.fetch_kr(fetcher, ["005930", "000660"])
    us = prices.fetch_us(fetcher, ["NVDA", "XOM"], {})
    for key, q in [*kr.items(), *us.items()]:
        log.ok(f"  시세 {key}: {q.price} ({q.session}, 당일 {q.day_pct}%)")
    if len(kr) < 2 or len(us) < 2:
        log.warn("  ✗ 시세: 일부 종목을 못 받았습니다")
        ok = False

    log.info(f"  Claude: {'켜짐' if claude.available() else '없음 — 규칙 알림만'}")
    log.info(f"  텔레그램: 토큰 {'있음' if telegram_token() else '없음'}, "
             f"수신자 {len(watch_chat_ids())}명")
    return 0 if ok else 1

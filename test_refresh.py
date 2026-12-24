"""Checks when saved times are fetched again. Runs in plain Python: python test_refresh.py"""
import asyncio
import json
import sys
import types
from types import SimpleNamespace

js = types.ModuleType("js")
js.JSON = SimpleNamespace(parse=lambda text: json.loads(text, object_hook=lambda d: SimpleNamespace(**d)))
js.Headers = SimpleNamespace(new=dict)
js.Response = SimpleNamespace(new=lambda body, status, headers: SimpleNamespace(body=body, status=status, headers=headers))
js.fetch = None
sys.modules["js"] = js
sys.path.insert(0, "src")
import worker  # noqa: E402

OLD = json.dumps({"data": {"salah": ["old"], "iqamah": ["old"]}})
NEW = json.dumps({"data": {"salah": ["new"], "iqamah": ["new"]}})
EMPTY = json.dumps({"data": {"salah": [], "iqamah": []}})
KEY = "time-range:1:no:2026-12-01:2026-12-31"
NOW = 1_800_000_000
worker.time = SimpleNamespace(time=lambda: NOW)


class FakeKV:
    def __init__(self, value=None, fetched_at=None, broken=False):
        self.saved = {}
        self.broken = broken
        if value is not None:
            metadata = None if fetched_at is None else SimpleNamespace(fetched_at=fetched_at)
            self.saved[KEY] = (value, metadata)

    async def get(self, key):
        return self.saved.get(key, (None, None))[0]

    async def getWithMetadata(self, key):
        value, metadata = self.saved.get(key, (None, None))
        return SimpleNamespace(value=value, metadata=metadata)

    async def put(self, key, value, options=None):
        if self.broken:
            raise RuntimeError("daily limit reached")
        self.saved[key] = (value, options.metadata if options else None)


def request(kv, upstream, max_age="3600"):
    calls = []

    async def fetch_upstream(*args):
        calls.append(args)
        if isinstance(upstream, Exception):
            raise upstream
        return upstream

    worker._fetch_upstream = fetch_upstream
    env = SimpleNamespace(SALAH_KV=kv, MASJID_ID="1")
    if max_age is not None:
        env.CACHE_MAX_AGE_SECONDS = max_age
    url = "https://x/?from_date=2026-12-01&to_date=2026-12-31&masjid_detail=no"
    response = asyncio.run(worker.on_fetch(SimpleNamespace(method="GET", url=url), env))
    return response.status, response.body, response.headers["X-Cache-Status"], len(calls)


def check(name, actual, expected):
    if actual != expected:
        raise SystemExit(f"FAIL: {name}\n  expected {expected}\n  got      {actual}")
    print(f"PASS: {name}")


ok = (200, NEW)
kv = FakeKV()
check("first request is fetched", request(kv, ok), (200, NEW, "MISS", 1))
check("and saved with its time", kv.saved[KEY][1].fetched_at, NOW)
check("then served from the cache", request(kv, ok), (200, NEW, "HIT", 0))
check("fresh times are not fetched again", request(FakeKV(OLD, NOW - 3599), ok), (200, OLD, "HIT", 0))
kv = FakeKV(OLD, NOW - 3600)
check("hour-old times are fetched again", request(kv, ok), (200, NEW, "REFRESHED", 1))
check("and replaced", kv.saved[KEY][0], NEW)
check("times saved before this existed are fetched again", request(FakeKV(OLD), ok), (200, NEW, "REFRESHED", 1))
for name, bad in {"an error": (500, "x"), "no times": (200, EMPTY), "not JSON": (200, "<html>"), "no answer": OSError("down")}.items():
    kv = FakeKV(OLD, 0)
    check(f"{name} from Masjidal: saved times are served", request(kv, bad), (200, OLD, "STALE", 1))
    check("and kept", kv.saved[KEY][0], OLD)
check("nothing saved and Masjidal down: an error", request(FakeKV(), OSError("down"))[0], 502)
kv = FakeKV()
check("an empty answer is passed on", request(kv, (200, EMPTY)), (200, EMPTY, "MISS", 1))
check("but not saved", kv.saved, {})
check("a failed save still answers", request(FakeKV(broken=True), ok), (200, NEW, "MISS", 1))

# The personal copy: no CACHE_MAX_AGE_SECONDS.
check("personal copy keeps saved times for good", request(FakeKV(OLD), ok, None), (200, OLD, "HIT", 0))
kv = FakeKV()
check("personal copy saves on a miss", request(kv, ok, None), (200, NEW, "MISS", 1))
check("without a time, as before", kv.saved[KEY], (NEW, None))

worker._current_month_range = lambda: ("2026-12-01", "2026-12-31")
for max_age, metadata in (("3600", SimpleNamespace(fetched_at=NOW)), (None, None)):
    kv = FakeKV()

    async def fetch_new(*args):
        return ok

    worker._fetch_upstream = fetch_new
    env = SimpleNamespace(SALAH_KV=kv, MASJID_ID="1", CACHE_MAX_AGE_SECONDS=max_age)
    asyncio.run(worker.on_scheduled(None, env))
    check(f"daily refresh saves (max age {max_age})", kv.saved, {KEY.replace(":no:", ":yes:"): (NEW, metadata)})

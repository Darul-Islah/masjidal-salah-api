// Runs without Cloudflare or Masjidal: bun test
import { afterAll, beforeEach, expect, setSystemTime, test } from "bun:test";
import worker from "./worker";

const times = (name: string) => JSON.stringify({ data: { salah: [name], iqamah: [name] } });
const OLD = times("old");
const NEW = times("new");
const EMPTY = JSON.stringify({ data: { salah: [], iqamah: [] } });
const KEY = "time-range:1:no:2026-12-01:2026-12-31";
const RANGE = "/?from_date=2026-12-01&to_date=2026-12-31&masjid_detail=no";
const NOW = Date.UTC(2026, 11, 15) / 1000;
const HOUR = "3600";

type Upstream = [number, string] | Error;
const ok: Upstream = [200, NEW];
const realFetch = globalThis.fetch;
let calls: URL[] = [];

beforeEach(() => {
  calls = [];
  setSystemTime(new Date(NOW * 1000));
});
afterAll(() => {
  globalThis.fetch = realFetch;
  setSystemTime();
});

class FakeKV {
  saved = new Map<string, { value: string; metadata: any }>();
  constructor(value?: string, fetchedAt?: number, private broken = false) {
    if (value !== undefined) {
      this.saved.set(KEY, { value, metadata: fetchedAt === undefined ? null : { fetched_at: fetchedAt } });
    }
  }
  async getWithMetadata(key: string) {
    return this.saved.get(key) ?? { value: null, metadata: null };
  }
  async put(key: string, value: string, options?: any) {
    if (this.broken) throw new Error("daily limit reached");
    this.saved.set(key, { value, metadata: options?.metadata ?? null });
  }
}

function setUp(kv: FakeKV | undefined, upstream: Upstream, maxAge?: string): any {
  globalThis.fetch = (async (url: string) => {
    calls.push(new URL(url));
    if (upstream instanceof Error) throw upstream;
    return new Response(upstream[1], { status: upstream[0] });
  }) as any;
  return { SALAH_KV: kv, MASJID_ID: "1", CACHE_MAX_AGE_SECONDS: maxAge };
}

async function request(kv: FakeKV | undefined, upstream: Upstream, maxAge?: string, path = RANGE, method = "GET") {
  calls = [];
  const env = setUp(kv, upstream, maxAge);
  const response = await worker.fetch(new Request(`https://x${path}`, { method }) as any, env);
  return [response.status, await response.text(), response.headers.get("X-Cache-Status"), calls.length];
}

test("the first request is fetched and saved, then served from the cache", async () => {
  const kv = new FakeKV();
  expect(await request(kv, ok, HOUR)).toEqual([200, NEW, "MISS", 1]);
  expect(kv.saved.get(KEY)).toEqual({ value: NEW, metadata: { fetched_at: NOW } });
  expect(await request(kv, ok, HOUR)).toEqual([200, NEW, "HIT", 0]);
});

test("fresh times are not fetched again", async () => {
  expect(await request(new FakeKV(OLD, NOW - 3599), ok, HOUR)).toEqual([200, OLD, "HIT", 0]);
});

test("hour-old times are fetched again and replaced", async () => {
  const kv = new FakeKV(OLD, NOW - 3600);
  expect(await request(kv, ok, HOUR)).toEqual([200, NEW, "REFRESHED", 1]);
  expect(kv.saved.get(KEY)!.value).toBe(NEW);
});

test("times saved without a time are fetched again", async () => {
  expect(await request(new FakeKV(OLD), ok, HOUR)).toEqual([200, NEW, "REFRESHED", 1]);
});

const BAD_ANSWERS: [string, Upstream][] = [
  ["an error", [500, "x"]],
  ["no times", [200, EMPTY]],
  ["not JSON", [200, "<html>"]],
  ["no answer", new Error("down")],
];
test.each(BAD_ANSWERS)("%s from Masjidal: saved times are served and kept", async (_name, bad) => {
  const kv = new FakeKV(OLD, 0);
  expect(await request(kv, bad, HOUR)).toEqual([200, OLD, "STALE", 1]);
  expect(kv.saved.get(KEY)!.value).toBe(OLD);
});

test.each([HOUR, undefined])("nothing saved and Masjidal down: an error (max age %p)", async (maxAge) => {
  expect((await request(new FakeKV(), new Error("down"), maxAge))[0]).toBe(502);
});

test.each([HOUR, undefined])("an empty answer is passed on but not saved (max age %p)", async (maxAge) => {
  const kv = new FakeKV();
  expect(await request(kv, [200, EMPTY], maxAge)).toEqual([200, EMPTY, "MISS", 1]);
  expect(kv.saved.size).toBe(0);
});

test.each([HOUR, undefined])("a failed save still answers (max age %p)", async (maxAge) => {
  expect(await request(new FakeKV(undefined, undefined, true), ok, maxAge)).toEqual([200, NEW, "MISS", 1]);
});

test("the personal copy keeps saved times for good", async () => {
  expect(await request(new FakeKV(OLD), ok)).toEqual([200, OLD, "HIT", 0]);
});

test("the personal copy saves on a miss, without a time", async () => {
  const kv = new FakeKV();
  expect(await request(kv, ok)).toEqual([200, NEW, "MISS", 1]);
  expect(kv.saved.get(KEY)).toEqual({ value: NEW, metadata: null });
});

test("without KV, every request is fetched", async () => {
  expect(await request(undefined, ok)).toEqual([200, NEW, "BYPASS", 1]);
});

test.each([HOUR, undefined])("the daily refresh saves times, but not an empty answer (max age %p)", async (maxAge) => {
  const kv = new FakeKV();
  await worker.scheduled({} as any, setUp(kv, [200, EMPTY], maxAge));
  expect(kv.saved.size).toBe(0);
  await worker.scheduled({} as any, setUp(kv, ok, maxAge));
  expect([...kv.saved]).toEqual([
    [KEY.replace(":no:", ":yes:"), { value: NEW, metadata: maxAge ? { fetched_at: NOW } : null }],
  ]);
});

test("unpadded dates work and share a cache entry with padded ones", async () => {
  const kv = new FakeKV();
  expect((await request(kv, ok, undefined, "/?from_date=2026-9-1&to_date=2026-10-01"))[0]).toBe(200);
  expect(calls[0]!.search).toBe("?masjid_id=1&masjid_detail=yes&from_date=2026-09-01&to_date=2026-10-01");
  expect((await request(kv, ok, undefined, "/?from_date=2026-09-01&to_date=2026-10-1"))[2]).toBe("HIT");
});

test("missing and empty parameters use the current month", async () => {
  for (const path of ["/api/time-range", "/?from_date=&to_date=&masjid_detail="]) {
    const kv = new FakeKV();
    await request(kv, ok, undefined, path);
    expect([...kv.saved.keys()]).toEqual([KEY.replace(":no:", ":yes:")]);
  }
  setSystemTime(new Date("2028-02-10T00:00:00Z"));
  const kv = new FakeKV();
  await request(kv, ok, undefined, "/");
  expect([...kv.saved.keys()]).toEqual(["time-range:1:yes:2028-02-01:2028-02-29"]);
});

test.each([
  ["/?from_date=2026-13-01", 400, "from_date must use YYYY-MM-DD format."],
  ["/?to_date=2026-02-30", 400, "to_date must use YYYY-MM-DD format."],
  ["/?from_date=2026-12-31&to_date=2026-12-01", 400, "from_date must be less than or equal to to_date."],
  ["/?masjid_detail=junk", 400, "masjid_detail must be yes or no."],
  ["/other", 404, "Not found."],
])("%s is refused", async (path, status, error) => {
  expect(await request(new FakeKV(), ok, undefined, path)).toEqual([status, JSON.stringify({ error }), null, 0]);
});

test("only GET and OPTIONS are allowed", async () => {
  expect((await request(new FakeKV(), ok, undefined, "/", "POST"))[0]).toBe(405);
  expect(await request(new FakeKV(), ok, undefined, "/", "OPTIONS")).toEqual([204, "", null, 0]);
});

interface Env {
  MASJID_ID?: string;
  SALAH_KV?: KVNamespace;
  CACHE_MAX_AGE_SECONDS?: string;
}

interface Query {
  masjidId: string;
  masjidDetail: string;
  fromDate: string;
  toDate: string;
}

interface Result {
  status: number;
  body: string;
  cacheStatus: string;
}

const UPSTREAM_URL = "https://masjidal.com/api/v1/time/range";
const SUPPORTED_PATHS = new Set(["/", "/api/time-range"]);

function corsHeaders(cacheStatus?: string): Record<string, string> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
  };
  if (cacheStatus !== undefined) headers["X-Cache-Status"] = cacheStatus;
  return headers;
}

function errorResponse(error: string, status: number): Response {
  return new Response(JSON.stringify({ error }), { status, headers: corsHeaders() });
}

function currentMonthRange(): [string, string] {
  const now = new Date();
  const year = now.getUTCFullYear();
  const month = now.getUTCMonth();
  const format = (date: Date) => date.toISOString().slice(0, 10);
  return [format(new Date(Date.UTC(year, month, 1))), format(new Date(Date.UTC(year, month + 1, 0)))];
}

/** Returns the date as zero-padded YYYY-MM-DD (2026-9-1 is accepted), or null if it isn't a real date. */
function normalizeDate(value: string): string | null {
  const match = /^(?!0000)(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(value);
  if (!match) return null;

  const normalized = `${match[1]}-${match[2]!.padStart(2, "0")}-${match[3]!.padStart(2, "0")}`;
  const date = new Date(`${normalized}T00:00:00Z`);
  // JavaScript rolls Feb 30 over to March, so check that the date survives.
  if (Number.isNaN(date.getTime()) || date.toISOString().slice(0, 10) !== normalized) return null;
  return normalized;
}

function cacheKey(query: Query): string {
  return `time-range:${query.masjidId}:${query.masjidDetail}:${query.fromDate}:${query.toDate}`;
}

/** Seconds before saved times are fetched again, or null to keep them for good. */
function cacheMaxAge(env: Env): number | null {
  return env.CACHE_MAX_AGE_SECONDS === undefined ? null : Number(env.CACHE_MAX_AGE_SECONDS);
}

function nowInSeconds(): number {
  return Math.floor(Date.now() / 1000);
}

async function fetchUpstream(query: Query): Promise<{ status: number; body: string }> {
  const params = new URLSearchParams({
    masjid_id: query.masjidId,
    masjid_detail: query.masjidDetail,
    from_date: query.fromDate,
    to_date: query.toDate,
  });
  const response = await fetch(`${UPSTREAM_URL}?${params}`);
  return { status: response.status, body: await response.text() };
}

/** Masjidal can answer 200 without any times; those answers must never be saved. */
function hasTimes(body: string): boolean {
  try {
    const { salah, iqamah } = JSON.parse(body).data;
    return Array.isArray(salah) && salah.length > 0 && Array.isArray(iqamah) && iqamah.length > 0;
  } catch {
    return false;
  }
}

/** Saves times, with when they were fetched if they expire. A failed save is only logged. */
async function save(kv: KVNamespace, key: string, body: string, maxAge: number | null): Promise<boolean> {
  try {
    await kv.put(key, body, maxAge === null ? undefined : { metadata: { fetched_at: nowInSeconds() } });
    return true;
  } catch (error) {
    console.log(`Could not save ${key}: ${error}`);
    return false;
  }
}

/** Serves saved times, fetching them if there are none or they are too old. */
async function getTimes(env: Env, query: Query): Promise<Result> {
  const kv = env.SALAH_KV;
  const key = cacheKey(query);
  const maxAge = cacheMaxAge(env);

  let saved: string | null = null;
  if (kv) {
    const { value, metadata } = await kv.getWithMetadata<{ fetched_at?: number }>(key);
    saved = value;
    const fetchedAt = metadata?.fetched_at;
    const fresh = maxAge === null || (fetchedAt !== undefined && nowInSeconds() - fetchedAt < maxAge);
    if (saved !== null && fresh) return { status: 200, body: saved, cacheStatus: "HIT" };
  }

  let status: number;
  let body: string;
  try {
    ({ status, body } = await fetchUpstream(query));
  } catch (error) {
    console.log(`Masjidal could not be reached: ${error}`);
    status = 502;
    body = JSON.stringify({ error: "Prayer times are unavailable." });
  }

  if (!kv) return { status, body, cacheStatus: "BYPASS" };

  if (status === 200 && hasTimes(body)) {
    await save(kv, key, body, maxAge);
    return { status, body, cacheStatus: saved === null ? "MISS" : "REFRESHED" };
  }

  if (saved !== null) {
    console.log(`Serving saved times for ${key}: Masjidal answered ${status}.`);
    return { status: 200, body: saved, cacheStatus: "STALE" };
  }

  return { status, body, cacheStatus: "MISS" };
}

export default {
  async fetch(request, env): Promise<Response> {
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: corsHeaders() });
    if (request.method !== "GET") return errorResponse("Method not allowed.", 405);

    const { pathname, searchParams } = new URL(request.url);
    if (!SUPPORTED_PATHS.has(pathname)) return errorResponse("Not found.", 404);

    // An empty parameter counts as missing.
    const [defaultFrom, defaultTo] = currentMonthRange();
    const fromDate = normalizeDate(searchParams.get("from_date") || defaultFrom);
    if (fromDate === null) return errorResponse("from_date must use YYYY-MM-DD format.", 400);
    const toDate = normalizeDate(searchParams.get("to_date") || defaultTo);
    if (toDate === null) return errorResponse("to_date must use YYYY-MM-DD format.", 400);
    if (fromDate > toDate) return errorResponse("from_date must be less than or equal to to_date.", 400);

    // The value becomes part of the cache key, so anything else could fill the cache with junk.
    const masjidDetail = searchParams.get("masjid_detail") || "yes";
    if (masjidDetail !== "yes" && masjidDetail !== "no") return errorResponse("masjid_detail must be yes or no.", 400);

    const masjidId = env.MASJID_ID?.trim();
    if (!masjidId) return errorResponse("MASJID_ID is not configured.", 500);

    const { status, body, cacheStatus } = await getTimes(env, { masjidId, masjidDetail, fromDate, toDate });
    return new Response(body, { status, headers: corsHeaders(cacheStatus) });
  },

  async scheduled(_controller, env): Promise<void> {
    const kv = env.SALAH_KV;
    if (!kv) {
      console.log("Scheduled refresh skipped because SALAH_KV is not configured.");
      return;
    }
    const masjidId = env.MASJID_ID?.trim();
    if (!masjidId) {
      console.log("Scheduled refresh skipped because MASJID_ID is not configured.");
      return;
    }

    const [fromDate, toDate] = currentMonthRange();
    const query = { masjidId, masjidDetail: "yes", fromDate, toDate };
    const { status, body } = await fetchUpstream(query);
    if (status !== 200) {
      console.log(`Scheduled refresh failed with status ${status}.`);
      return;
    }
    if (!hasTimes(body)) {
      console.log("Scheduled refresh skipped because Masjidal sent no times.");
      return;
    }

    const key = cacheKey(query);
    if (await save(kv, key, body, cacheMaxAge(env))) console.log(`Cached current month payload under ${key}.`);
  },
} satisfies ExportedHandler<Env>;

# pyright: reportMissingImports=false
from js import JSON, Response, fetch, Headers
import json
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlencode, urlparse


UPSTREAM_URL = "https://masjidal.com/api/v1/time/range"
SUPPORTED_PATHS = {"/", "/api/time-range"}


def _cors_headers(cache_status=None):
    header_values = {
        "Content-Type": "application/json",
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, Authorization",
    }
    if cache_status is not None:
        header_values["X-Cache-Status"] = cache_status
    return Headers.new(header_values.items())


def _json_response(payload, status=200, cache_status=None):
    return Response.new(
        json.dumps(payload),
        status=status,
        headers=_cors_headers(cache_status=cache_status),
    )


def _empty_response(status=204):
    return Response.new("", status=status, headers=_cors_headers())


def _current_month_range():
    first_day = datetime.utcnow().replace(day=1)
    next_month = (first_day + timedelta(days=32)).replace(day=1)
    last_day = next_month - timedelta(days=1)
    return first_day.strftime("%Y-%m-%d"), last_day.strftime("%Y-%m-%d")


def _read_query_params(request):
    parsed_url = urlparse(str(request.url))
    params = parse_qs(parsed_url.query)
    return parsed_url.path, {
        "from_date": params.get("from_date", [None])[0],
        "to_date": params.get("to_date", [None])[0],
        "masjid_detail": params.get("masjid_detail", ["yes"])[0],
    }


def _validate_date(value, field_name):
    if value is None:
        return None

    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return f"{field_name} must use YYYY-MM-DD format."

    return None


def _kv_namespace(env):
    return getattr(env, "SALAH_KV", None)


def _cache_key(masjid_id, masjid_detail, from_date, to_date):
    return f"time-range:{masjid_id}:{masjid_detail}:{from_date}:{to_date}"


def _get_masjid_id(env):
    masjid_id = getattr(env, "MASJID_ID", None)
    if masjid_id is None:
        return None

    return str(masjid_id).strip() or None


async def _fetch_upstream(masjid_id, masjid_detail, from_date, to_date):
    upstream_query = urlencode(
        {
            "masjid_id": masjid_id,
            "masjid_detail": masjid_detail,
            "from_date": from_date,
            "to_date": to_date,
        }
    )
    upstream_response = await fetch(f"{UPSTREAM_URL}?{upstream_query}")
    return int(upstream_response.status), await upstream_response.text()


async def _read_cached_payload(env, cache_key):
    kv_namespace = _kv_namespace(env)
    if kv_namespace is None:
        return None

    return await kv_namespace.get(cache_key)


async def _write_cached_payload(env, cache_key, payload):
    kv_namespace = _kv_namespace(env)
    if kv_namespace is None:
        return False

    await kv_namespace.put(cache_key, payload)
    return True


def _cache_max_age(env):
    """Seconds before a saved payload is fetched again, or None to keep it for good."""
    max_age = getattr(env, "CACHE_MAX_AGE_SECONDS", None)
    return None if max_age is None else int(str(max_age))


def _has_times(payload):
    """Masjidal can answer 200 without any times; never save that over good ones."""
    try:
        data = json.loads(payload)["data"]
        return bool(data["salah"]) and bool(data["iqamah"])
    except (ValueError, KeyError, TypeError):
        return False


async def _save_with_time(env, cache_key, payload):
    """Save a payload with the time it was fetched. A failed save is only logged."""
    try:
        options = JSON.parse(json.dumps({"metadata": {"fetched_at": int(time.time())}}))
        await _kv_namespace(env).put(cache_key, payload, options)
    except Exception as exc:
        print(f"Could not save {cache_key}: {exc}")


async def _serve_refreshing(env, cache_key, max_age, upstream_args):
    """Serve saved times, fetching them again once they are older than max_age.

    If Masjidal is down or answers without times, the saved ones are served.
    """
    saved = await _kv_namespace(env).getWithMetadata(cache_key)
    payload = saved.value
    fetched_at = getattr(saved.metadata, "fetched_at", None)
    if payload is not None and fetched_at is not None and time.time() - fetched_at < max_age:
        return 200, payload, "HIT"

    try:
        status, body = await _fetch_upstream(*upstream_args)
    except Exception as exc:
        print(f"Masjidal could not be reached: {exc}")
        status, body = 502, json.dumps({"error": "Prayer times are unavailable."})

    if status == 200 and _has_times(body):
        await _save_with_time(env, cache_key, body)
        return 200, body, "MISS" if payload is None else "REFRESHED"

    if payload is not None:
        print(f"Serving saved times for {cache_key}: Masjidal answered {status}.")
        return 200, payload, "STALE"

    return status, body, "MISS"


async def on_fetch(request, env):
    method = str(request.method).upper()

    if method == "OPTIONS":
        return _empty_response()

    if method != "GET":
        return _json_response({"error": "Method not allowed."}, status=405)

    path, query = _read_query_params(request)
    if path not in SUPPORTED_PATHS:
        return _json_response({"error": "Not found."}, status=404)

    default_from_date, default_to_date = _current_month_range()
    from_date = query["from_date"] or default_from_date
    to_date = query["to_date"] or default_to_date

    for field_name, value in (("from_date", from_date), ("to_date", to_date)):
        validation_error = _validate_date(value, field_name)
        if validation_error:
            return _json_response({"error": validation_error}, status=400)

    if from_date > to_date:
        return _json_response(
            {"error": "from_date must be less than or equal to to_date."},
            status=400,
        )

    masjid_id = _get_masjid_id(env)
    if masjid_id is None:
        return _json_response(
            {"error": "MASJID_ID is not configured."},
            status=500,
        )

    cache_key = _cache_key(
        masjid_id,
        query["masjid_detail"],
        from_date,
        to_date,
    )
    max_age = _cache_max_age(env)
    if max_age is not None and _kv_namespace(env) is not None:
        status, body, cache_status = await _serve_refreshing(
            env,
            cache_key,
            max_age,
            (masjid_id, query["masjid_detail"], from_date, to_date),
        )
        return Response.new(
            body,
            status=status,
            headers=_cors_headers(cache_status=cache_status),
        )

    cached_payload = await _read_cached_payload(env, cache_key)
    if cached_payload is not None:
        return Response.new(
            cached_payload,
            status=200,
            headers=_cors_headers(cache_status="HIT"),
        )

    upstream_status, upstream_body = await _fetch_upstream(
        masjid_id,
        query["masjid_detail"],
        from_date,
        to_date,
    )

    cache_status = "BYPASS"
    if _kv_namespace(env) is not None:
        cache_status = "MISS"
        if upstream_status == 200:
            await _write_cached_payload(env, cache_key, upstream_body)

    return Response.new(
        upstream_body,
        status=upstream_status,
        headers=_cors_headers(cache_status=cache_status),
    )


async def on_scheduled(controller, env):
    kv_namespace = _kv_namespace(env)
    if kv_namespace is None:
        print("Scheduled refresh skipped because SALAH_KV is not configured.")
        return

    from_date, to_date = _current_month_range()
    masjid_id = _get_masjid_id(env)
    if masjid_id is None:
        print("Scheduled refresh skipped because MASJID_ID is not configured.")
        return

    cache_key = _cache_key(masjid_id, "yes", from_date, to_date)
    upstream_status, upstream_body = await _fetch_upstream(
        masjid_id,
        "yes",
        from_date,
        to_date,
    )

    if upstream_status != 200:
        print(f"Scheduled refresh failed with status {upstream_status}.")
        return

    if _cache_max_age(env) is None:
        await _write_cached_payload(env, cache_key, upstream_body)
    elif _has_times(upstream_body):
        await _save_with_time(env, cache_key, upstream_body)
    else:
        print("Scheduled refresh skipped because Masjidal sent no times.")
        return
    print(f"Cached current month payload under {cache_key}.")

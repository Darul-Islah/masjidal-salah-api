# pyright: reportMissingImports=false
from js import Response, fetch, Headers
import json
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

    await _write_cached_payload(env, cache_key, upstream_body)
    print(f"Cached current month payload under {cache_key}.")

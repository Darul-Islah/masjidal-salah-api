import json
import os
from datetime import datetime, timedelta

import httpx

from mobile_api_client import (
    DEFAULT_BASE_URL,
    PrayerTimesClientError,
    build_prayer_times_url,
    fetch_prayer_times_response,
)


REQUIRED_TOP_LEVEL_KEYS = {"status", "data", "message"}
REQUIRED_SALAH_FIELDS = {
    "date",
    "hijri_date",
    "hijri_month",
    "day",
    "fajr",
    "sunrise",
    "zuhr",
    "asr",
    "maghrib",
    "isha",
}
REQUIRED_IQAMAH_FIELDS = {
    "date",
    "fajr",
    "zuhr",
    "asr",
    "maghrib",
    "isha",
}


def _fail(message, *, details=None, exit_code=1):
    print(f"FAIL: {message}")
    if details is not None:
        if isinstance(details, (dict, list)):
            print(json.dumps(details, indent=4))
        else:
            print(details)
    raise SystemExit(exit_code)


def _assert(condition, message, *, details=None):
    if not condition:
        _fail(message, details=details)


def _print_check(message):
    print(f"PASS: {message}")


def _month_range(target_date):
    first_day = target_date.replace(day=1)
    next_month = (first_day + timedelta(days=32)).replace(day=1)
    last_day = next_month - timedelta(days=1)
    return first_day.strftime("%Y-%m-%d"), last_day.strftime("%Y-%m-%d")


def _resolve_target_date():
    override = os.getenv("SALAH_TIMES_TEST_DATE")
    if not override:
        return datetime.now().astimezone().date()

    try:
        return datetime.strptime(override, "%Y-%m-%d").date()
    except ValueError:
        _fail(
            "SALAH_TIMES_TEST_DATE must use YYYY-MM-DD format.",
            details={"value": override},
        )


def _find_entry(entries, formatted_date):
    return next((entry for entry in entries if entry.get("date") == formatted_date), None)


def _assert_payload_shape(payload):
    missing_top_level = REQUIRED_TOP_LEVEL_KEYS - set(payload.keys())
    _assert(
        not missing_top_level,
        "Worker payload is missing expected top-level keys.",
        details={"missing": sorted(missing_top_level), "payload_keys": list(payload.keys())},
    )

    data = payload.get("data")
    _assert(isinstance(data, dict), "Worker payload 'data' must be an object.", details=payload)

    salah_entries = data.get("salah")
    iqamah_entries = data.get("iqamah")
    _assert(isinstance(salah_entries, list) and salah_entries, "Payload must include non-empty salah timings.", details=data)
    _assert(isinstance(iqamah_entries, list) and iqamah_entries, "Payload must include non-empty iqamah timings.", details=data)

    missing_salah_fields = REQUIRED_SALAH_FIELDS - set(salah_entries[0].keys())
    missing_iqamah_fields = REQUIRED_IQAMAH_FIELDS - set(iqamah_entries[0].keys())
    _assert(
        not missing_salah_fields,
        "Sample salah entry is missing required fields.",
        details={"missing": sorted(missing_salah_fields), "entry": salah_entries[0]},
    )
    _assert(
        not missing_iqamah_fields,
        "Sample iqamah entry is missing required fields.",
        details={"missing": sorted(missing_iqamah_fields), "entry": iqamah_entries[0]},
    )

    return data


def _test_monthly_page(base_url, from_date, to_date):
    request_url = build_prayer_times_url(
        base_url=base_url,
        from_date=from_date,
        to_date=to_date,
    )
    print(f"Fetching monthly timings from {request_url} ...")

    response = fetch_prayer_times_response(
        base_url=base_url,
        from_date=from_date,
        to_date=to_date,
    )
    data = _assert_payload_shape(response.payload)

    _assert(
        len(data["salah"]) >= 28,
        "Monthly page should include a full month of salah entries.",
        details={"entry_count": len(data["salah"]), "url": response.url},
    )
    _assert(
        len(data["salah"]) == len(data["iqamah"]),
        "Salah and iqamah monthly counts should match.",
        details={"salah": len(data["salah"]), "iqamah": len(data["iqamah"]), "url": response.url},
    )

    _print_check("Monthly timings payload includes valid salah and iqamah collections.")
    print(f"Cache header on monthly request: {response.headers.get('x-cache-status', '<missing>')}")
    print("Sample salah entry:")
    print(json.dumps(data["salah"][0], indent=4))
    print("Sample iqamah entry:")
    print(json.dumps(data["iqamah"][0], indent=4))
    return response


def _test_today_page(base_url, target_date):
    from_date, to_date = _month_range(target_date)
    response = fetch_prayer_times_response(
        base_url=base_url,
        from_date=from_date,
        to_date=to_date,
    )
    data = _assert_payload_shape(response.payload)

    formatted_date = f"{target_date.strftime('%A')}, {target_date.strftime('%b')} {target_date.day}, {target_date.year}"
    salah_entry = _find_entry(data["salah"], formatted_date)
    iqamah_entry = _find_entry(data["iqamah"], formatted_date)

    _assert(
        salah_entry is not None,
        "Today's salah card is missing from the monthly payload.",
        details={"expected_date": formatted_date, "available_dates": [entry.get("date") for entry in data["salah"][:5]]},
    )
    _assert(
        iqamah_entry is not None,
        "Today's iqamah card is missing from the monthly payload.",
        details={"expected_date": formatted_date, "available_dates": [entry.get("date") for entry in data["iqamah"][:5]]},
    )

    _print_check("Today's page data exists for both salah and iqamah views.")
    print("Today's salah entry:")
    print(json.dumps(salah_entry, indent=4))
    print("Today's iqamah entry:")
    print(json.dumps(iqamah_entry, indent=4))


def _test_error_responses(base_url, from_date, to_date):
    print("Verifying API error messages ...")

    try:
        fetch_prayer_times_response(
            base_url=base_url,
            from_date="2026-13-01",
            to_date=to_date,
        )
    except PrayerTimesClientError as exc:
        _assert(exc.status_code == 400, "Invalid date should return HTTP 400.", details={"status_code": exc.status_code, "payload": exc.payload})
        error_message = (exc.payload or {}).get("error") if isinstance(exc.payload, dict) else None
        _assert(
            error_message == "from_date must use YYYY-MM-DD format.",
            "Invalid date error message changed unexpectedly.",
            details=exc.payload,
        )
        _print_check("Invalid date format returns the expected 400 error.")
    else:
        _fail("Invalid date request unexpectedly succeeded.")

    try:
        fetch_prayer_times_response(
            base_url=base_url,
            from_date=to_date,
            to_date=from_date,
        )
    except PrayerTimesClientError as exc:
        _assert(exc.status_code == 400, "Reversed date range should return HTTP 400.", details={"status_code": exc.status_code, "payload": exc.payload})
        error_message = (exc.payload or {}).get("error") if isinstance(exc.payload, dict) else None
        _assert(
            error_message == "from_date must be less than or equal to to_date.",
            "Reversed date range error message changed unexpectedly.",
            details=exc.payload,
        )
        _print_check("Reversed date range returns the expected 400 error.")
    else:
        _fail("Reversed date range request unexpectedly succeeded.")


def _test_cache_behavior(base_url, from_date, to_date):
    print("Verifying cache behavior with a dedicated request key ...")
    first_response = fetch_prayer_times_response(
        base_url=base_url,
        from_date=from_date,
        to_date=to_date,
        masjid_detail="no",
    )
    second_response = fetch_prayer_times_response(
        base_url=base_url,
        from_date=from_date,
        to_date=to_date,
        masjid_detail="no",
    )

    first_cache_status = first_response.headers.get("x-cache-status", "<missing>")
    second_cache_status = second_response.headers.get("x-cache-status", "<missing>")

    print(f"Cache status sequence: {first_cache_status} -> {second_cache_status}")

    _assert(
        first_cache_status in {"MISS", "HIT", "BYPASS"},
        "First cache response must include a recognized X-Cache-Status header.",
        details={"headers": first_response.headers, "url": first_response.url},
    )
    _assert(
        second_cache_status in {"HIT", "BYPASS"},
        "Second cache response must include a recognized X-Cache-Status header.",
        details={"headers": second_response.headers, "url": second_response.url},
    )

    if first_cache_status == "BYPASS" and second_cache_status == "BYPASS":
        _fail(
            "Cache verification failed because the worker bypassed KV on both requests.",
            details="Check the SALAH_KV binding and Wrangler local configuration before relying on cache behavior.",
        )

    if first_cache_status == "MISS":
        _assert(
            second_cache_status == "HIT",
            "Expected a cache HIT immediately after a MISS for the same request.",
            details={"first": first_cache_status, "second": second_cache_status},
        )
        _print_check("KV cache warms on first request and serves a HIT on the second request.")
        return

    if first_cache_status == "HIT":
        _print_check("Worker served the request from cache immediately; cache is already warm.")
        return

    _fail(
        "Cache verification returned an unexpected status sequence.",
        details={"first": first_cache_status, "second": second_cache_status},
    )


def run_test():
    base_url = os.getenv("SALAH_TIMES_BASE_URL", DEFAULT_BASE_URL)
    target_date = _resolve_target_date()
    from_date, to_date = _month_range(target_date)

    try:
        print(f"Testing mobile flows for local date {target_date.isoformat()} ...")
        monthly_response = _test_monthly_page(base_url, from_date, to_date)
        print("Top-level keys:")
        print(json.dumps(list(monthly_response.payload.keys()), indent=4))
        _test_today_page(base_url, target_date)
        _test_error_responses(base_url, from_date, to_date)
        _test_cache_behavior(base_url, from_date, to_date)
        print("SUCCESS: Mobile client coverage passed for today view, monthly view, API errors, and cache behavior.")
    except PrayerTimesClientError as exc:
        print(f"FAIL: Worker returned an API error: {exc}")
        if exc.status_code is not None:
            print(f"HTTP Status: {exc.status_code}")
        if exc.payload is not None:
            print(json.dumps(exc.payload, indent=4))
        raise SystemExit(1) from exc
    except httpx.HTTPError as exc:
        print(f"FAIL: Network error fetching from worker API: {exc}")
        raise SystemExit(1) from exc
    except SystemExit:
        raise
    except Exception as exc:
        print(f"FAIL: Unexpected error while testing mobile client flows: {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    run_test()

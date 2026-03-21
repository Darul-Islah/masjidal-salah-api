import json
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx


DEFAULT_BASE_URL = "http://127.0.0.1:8787"


@dataclass
class PrayerTimesResponse:
    url: str
    status_code: int
    headers: dict
    payload: dict


class PrayerTimesClientError(Exception):
    def __init__(self, message, status_code=None, payload=None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


def build_prayer_times_url(
    *,
    base_url=DEFAULT_BASE_URL,
    from_date=None,
    to_date=None,
    masjid_detail="yes",
):
    params = {}

    if from_date:
        params["from_date"] = from_date

    if to_date:
        params["to_date"] = to_date

    if masjid_detail:
        params["masjid_detail"] = masjid_detail

    query = urlencode(params)
    base_path = f"{base_url.rstrip('/')}/api/time-range"
    return f"{base_path}?{query}" if query else base_path


def fetch_prayer_times(
    *,
    base_url=DEFAULT_BASE_URL,
    from_date=None,
    to_date=None,
    masjid_detail="yes",
    headers=None,
    timeout=30.0,
):
    return fetch_prayer_times_response(
        base_url=base_url,
        from_date=from_date,
        to_date=to_date,
        masjid_detail=masjid_detail,
        headers=headers,
        timeout=timeout,
    ).payload


def fetch_prayer_times_response(
    *,
    base_url=DEFAULT_BASE_URL,
    from_date=None,
    to_date=None,
    masjid_detail="yes",
    headers=None,
    timeout=30.0,
):
    url = build_prayer_times_url(
        base_url=base_url,
        from_date=from_date,
        to_date=to_date,
        masjid_detail=masjid_detail,
    )

    response = httpx.get(
        url,
        headers={
            "Accept": "application/json",
            **(headers or {}),
        },
        timeout=timeout,
    )

    try:
        payload = response.json()
    except json.JSONDecodeError as exc:
        raise PrayerTimesClientError(
            f"Expected JSON response from {url}.",
            status_code=response.status_code,
            payload=response.text,
        ) from exc

    if response.is_error:
        raise PrayerTimesClientError(
            payload.get("error")
            or payload.get("message")
            or f"Request failed with status {response.status_code}.",
            status_code=response.status_code,
            payload=payload,
        )

    return PrayerTimesResponse(
        url=url,
        status_code=response.status_code,
        headers=dict(response.headers),
        payload=payload,
    )
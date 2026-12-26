# Salah Times Worker API

## Overview

This worker proxies Masjidal's time range API for a single masjid so your mobile app can call your own endpoint instead of the upstream service directly.

The worker is cache-first:

- it serves from Cloudflare KV when a cached payload exists
- it fetches from Masjidal on a cache miss or when KV is not configured
- it refreshes the current month's default payload once per day via a cron trigger

- Base path: `/api/time-range`
- Alias: `/`
- Method: `GET`
- Response format: `application/json`
- CORS: enabled with `Access-Control-Allow-Origin: *`
- Required env var: `MASJID_ID`
- Cache header: `X-Cache-Status` with `HIT`, `MISS`, or `BYPASS` (also `REFRESHED` or `STALE` on the Darul Islah copy)

## Query Parameters

| Name | Required | Format | Default | Notes |
| --- | --- | --- | --- | --- |
| `from_date` | No | `YYYY-MM-DD` | First day of current month | Inclusive start date |
| `to_date` | No | `YYYY-MM-DD` | Last day of current month | Inclusive end date |
| `masjid_detail` | No | `yes` or `no` | `yes` | Passed through to Masjidal; anything else is a `400` |

## Example Request

```text
GET /api/time-range?from_date=2026-03-01&to_date=2026-03-31
```

## Cache Behavior

- `HIT`: payload came from KV
- `MISS`: payload came from Masjidal and, if it contained times, was written into KV
- `BYPASS`: payload came from Masjidal because no `SALAH_KV` binding is configured

By default a saved payload is kept for good. When `CACHE_MAX_AGE_SECONDS` is set, as it is on the Darul Islah copy, a payload older than that is fetched again:

- `REFRESHED`: the saved payload was too old, so it was fetched again and saved
- `STALE`: it was too old, but Masjidal failed or sent no times, so the saved payload was served

## KV Setup

To enable persistent caching, create and bind a KV namespace:

```text
bunx wrangler kv namespace create SALAH_KV
bunx wrangler kv namespace create SALAH_KV --preview
```

Then replace the `id` and `preview_id` values in `wrangler.toml` with the returned namespace IDs.

## Success Response

The worker returns the full upstream JSON payload from Masjidal.

```json
{
  "status": "success",
  "data": {
    "salah": [
      {
        "date": "Sunday, Mar 1, 2026",
        "hijri_date": "12, 1447",
        "hijri_month": "Ramadan",
        "day": "Sunday",
        "fajr": "5:14AM",
        "sunrise": "6:30AM",
        "zuhr": "12:09PM",
        "asr": "4:04PM",
        "maghrib": "5:48PM",
        "isha": "7:03PM"
      }
    ],
    "iqamah": [
      {
        "date": "Sunday, Mar 1, 2026",
        "fajr": "5:34AM",
        "zuhr": "1:15PM",
        "asr": "4:30PM",
        "maghrib": "5:58PM",
        "isha": "7:30PM",
        "jummah1": "1:25PM",
        "jummah2": "2:30PM"
      }
    ],
    "reminder": {
      "message": "Please turn off your personal devices or switch them to vibrate mode during prayer.",
      "duration": "45"
    },
    "announcements": [],
    "general_setting": {
      "beep": "1",
      "layout": "landscape",
      "theme": "simple2",
      "timezone": "America/New_York"
    },
    "slideshow_setting": {
      "enabled": true,
      "duration": 20,
      "before_iqama": 1,
      "after_iqama": 0
    },
    "masjid_info": {
      "name": "Darul Islah",
      "location": "320 Fabry Terrace, Teaneck, NJ 07666, US",
      "phone": "(201) 692-7730",
      "logo": "https://...",
      "email": "info@darulislah.org",
      "website_url": "http://www.darulislah.org/"
    },
    "slideshow_images": []
  },
  "message": "Masjid Records"
}
```

## Error Responses

### 400 Bad Request

Returned when a date is invalid, the range is reversed, or `masjid_detail` is not `yes` or `no`.

```json
{
  "error": "from_date must use YYYY-MM-DD format."
}
```

```json
{
  "error": "from_date must be less than or equal to to_date."
}
```

```json
{
  "error": "masjid_detail must be yes or no."
}
```

### 404 Not Found

Returned for any path other than `/` or `/api/time-range`.

### 405 Method Not Allowed

Returned for non-`GET` requests other than `OPTIONS`.

### 502 Bad Gateway

Returned when Masjidal can't be reached and there are no saved times to serve.


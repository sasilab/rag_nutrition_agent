"""Open-Meteo tools (geocode + weather + air quality).

Copied (not imported) from EP02 per the "episode self-contained" rule.
Plain functions returning dicts — no framework wrapper. RAG retriever node
consumes the dicts directly.
"""

from typing import Optional

import requests

from ._capture import capture

HTTP_TIMEOUT = 15


def geocode(city: str) -> dict:
    """City name -> {lat, lon, name, country}. Raises ValueError if not found."""
    r = requests.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": city, "count": 1, "language": "en", "format": "json"},
        timeout=HTTP_TIMEOUT,
    )
    r.raise_for_status()
    results = r.json().get("results") or []
    if not results:
        raise ValueError(f"No geocoding result for '{city}'.")
    top = results[0]
    payload = {
        "lat": top["latitude"],
        "lon": top["longitude"],
        "name": top.get("name", city),
        "country": top.get("country", ""),
    }
    capture("coords", payload)
    return payload


def fetch_weather(latitude: float, longitude: float) -> dict:
    r = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": latitude,
            "longitude": longitude,
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,"
                       "precipitation,weather_code,wind_speed_10m",
            "timezone": "auto",
        },
        timeout=HTTP_TIMEOUT,
    )
    r.raise_for_status()
    cur = r.json().get("current") or {}
    payload = {
        "temp_c": cur.get("temperature_2m"),
        "feels_like_c": cur.get("apparent_temperature"),
        "humidity_pct": cur.get("relative_humidity_2m"),
        "wind_kmh": cur.get("wind_speed_10m"),
        "precip_mm": cur.get("precipitation"),
        "weather_code": cur.get("weather_code"),
    }
    capture("weather", payload)
    return payload


def fetch_air_quality(latitude: float, longitude: float) -> dict:
    r = requests.get(
        "https://air-quality-api.open-meteo.com/v1/air-quality",
        params={
            "latitude": latitude,
            "longitude": longitude,
            "current": "pm10,pm2_5,carbon_monoxide,nitrogen_dioxide,ozone,european_aqi",
            "timezone": "auto",
        },
        timeout=HTTP_TIMEOUT,
    )
    r.raise_for_status()
    cur = r.json().get("current") or {}
    payload = {
        "european_aqi": cur.get("european_aqi"),
        "pm2_5": cur.get("pm2_5"),
        "pm10": cur.get("pm10"),
        "no2": cur.get("nitrogen_dioxide"),
        "o3": cur.get("ozone"),
        "co": cur.get("carbon_monoxide"),
    }
    capture("pollution", payload)
    return payload

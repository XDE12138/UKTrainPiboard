"""Pure parser for Trainiac v1 live departures payloads.

The parser performs no network I/O and no configuration access. Callers fetch
the JSON payload and pass it here with the requested station, optional
destination filter and the current Unix time.

Protocol errors, station/filter mismatches and stale upstream responses raise
``ValueError`` instead of being presented as an empty departure board.
"""
import math
from datetime import datetime
from typing import Any, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sources.train import TrainBoardData, TrainDeparture

_LONDON = ZoneInfo("Europe/London")
_MAX_AGE_SECONDS = 60
_ALLOWED_SERVICE_CLASSES = ("passenger", "bus")


def _parse_datetime(value: Any, field: str) -> datetime:
    """Parse an offset-aware ISO 8601 datetime and reject naive values."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be an ISO 8601 timestamp")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} is not a valid ISO 8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a UTC offset")
    return parsed


def _uk_time(value: datetime) -> str:
    return value.astimezone(_LONDON).strftime("%H:%M")


def _place_name(value: Any, field: str, *, station_only: bool = False) -> str:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    place_type = value.get("type")
    name = value.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"{field}.name must be a non-empty string")
    if station_only and place_type != "station":
        raise ValueError(f"{field} must be a station")
    if place_type == "station":
        crs = value.get("crs")
        if not isinstance(crs, str) or not crs.strip():
            raise ValueError(f"{field}.crs must be a non-empty string")
        return name
    if place_type == "location":
        if station_only:
            raise ValueError(f"{field} must be a station")
        return name
    raise ValueError(f"{field}.type is not a valid place type")


def _station_crs(value: Any, field: str) -> str:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    if value.get("type") != "station":
        raise ValueError(f"{field} must be a station")
    crs = value.get("crs")
    if not isinstance(crs, str) or not crs.strip():
        raise ValueError(f"{field}.crs must be a non-empty string")
    return crs.strip().upper()


def _parse_time(value: Any, field: str) -> Tuple[datetime, str, Optional[datetime]]:
    """Validate a Trainiac Time object.

    Returns (scheduled, estimate_type, estimate_at). ``estimate_at`` is set
    only for ``forecast`` and ``actual`` estimates.
    """
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    if "scheduled" not in value:
        raise ValueError(f"{field}.scheduled is required")
    scheduled = _parse_datetime(value.get("scheduled"), f"{field}.scheduled")

    estimate = value.get("estimate")
    if not isinstance(estimate, dict):
        raise ValueError(f"{field}.estimate must be an object")
    estimate_type = estimate.get("type")
    if not isinstance(estimate_type, str):
        raise ValueError(f"{field}.estimate.type must be a string")

    if estimate_type in ("forecast", "actual"):
        if "at" not in estimate:
            raise ValueError(f"{field}.estimate.at is required")
        estimate_at = _parse_datetime(
            estimate.get("at"), f"{field}.estimate.at"
        )
        return scheduled, estimate_type, estimate_at

    if estimate_type in ("no_information", "delayed_no_estimate", "cancelled"):
        return scheduled, estimate_type, None

    raise ValueError(f"{field}.estimate.type is not supported")


def _parse_platform(value: Any, field: str) -> str:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    platform_type = value.get("type")
    if platform_type == "known":
        number = value.get("number")
        if not isinstance(number, str) or not number.strip():
            raise ValueError(f"{field}.number must be a non-empty string")
        number = number.strip()
        if number.casefold() == "bus":
            return ""
        return number
    if platform_type in ("withheld", "unknown"):
        # Never recover a withheld platform from time, calling points or
        # anywhere else in the payload.
        return ""
    raise ValueError(f"{field}.type is not a valid platform type")


def _parse_departure(item: Any, crs: str) -> Optional[TrainDeparture]:
    if not isinstance(item, dict):
        raise ValueError("data item must be an object")

    train = item.get("train")
    if not isinstance(train, dict):
        raise ValueError("departure.train must be an object")
    operator_info = train.get("operator")
    if not isinstance(operator_info, dict):
        raise ValueError("departure.train.operator must be an object")
    operator = operator_info.get("name")
    if not isinstance(operator, str) or not operator.strip():
        raise ValueError("departure.train.operator.name must be a non-empty string")

    service_class = item.get("service_class")
    if not isinstance(service_class, str) or not service_class.strip():
        raise ValueError("departure.service_class must be a non-empty string")
    service_class = service_class.strip().lower()

    advertised = item.get("advertised")
    if not isinstance(advertised, bool):
        raise ValueError("departure.advertised must be a boolean")

    destination = _place_name(item.get("destination"), "departure.destination")
    station = item.get("station")
    station_crs = _station_crs(station, "departure.station")
    if station_crs != crs:
        raise ValueError(
            f"departure.station.crs {station_crs!r} does not match requested {crs!r}"
        )
    _place_name(station, "departure.station", station_only=True)

    scheduled, estimate_type, estimate_at = _parse_time(
        item.get("departs"), "departure.departs"
    )
    platform = _parse_platform(item.get("platform"), "departure.platform")

    calling_points = item.get("calling_points")
    if not isinstance(calling_points, list):
        raise ValueError("departure.calling_points must be a list")
    calling_at: List[Tuple[str, str]] = []
    for index, point in enumerate(calling_points):
        if not isinstance(point, dict):
            raise ValueError(f"departure.calling_points[{index}] must be an object")
        stop_name = _place_name(
            point.get("station"),
            f"departure.calling_points[{index}].station",
        )
        stop_scheduled, _, _ = _parse_time(
            point.get("time"),
            f"departure.calling_points[{index}].time",
        )
        calling_at.append((stop_name, _uk_time(stop_scheduled)))

    # Hidden service classes and non-advertised stops are valid payload
    # entries, not protocol errors; they simply must not reach the board.
    if service_class not in _ALLOWED_SERVICE_CLASSES:
        return None
    if not advertised:
        return None
    # An actual estimate means the train has already left this station.
    if estimate_type == "actual":
        return None

    is_cancelled = estimate_type == "cancelled"
    if is_cancelled:
        estimated_dep = "Cancelled"
    elif estimate_type == "delayed_no_estimate":
        estimated_dep = "Delayed"
    elif estimate_type == "no_information":
        estimated_dep = ""
    elif estimate_type == "forecast":
        if estimate_at == scheduled:
            estimated_dep = "On time"
        else:
            estimated_dep = _uk_time(estimate_at)
    else:  # pragma: no cover - _parse_time restricts the allowed types
        raise ValueError("departure.estimate.type is not supported")

    return TrainDeparture(
        destination=destination,
        scheduled_dep=_uk_time(scheduled),
        estimated_dep=estimated_dep,
        platform=platform,
        operator=operator,
        calling_at=calling_at,
        is_cancelled=is_cancelled,
        is_bus=service_class == "bus",
        forecast_at=estimate_at.timestamp() if estimate_at is not None else None,
    )


def parse_departures(
    payload: Any,
    crs: str,
    dest: str,
    now: float,
) -> TrainBoardData:
    """Parse a Trainiac ``/v1/departures`` payload into ``TrainBoardData``.

    ``crs`` is the requested station and ``dest`` the optional ``calling_at``
    filter. ``now`` is Unix seconds. Raises ``ValueError`` for malformed
    responses, station/filter mismatches, impaired live data or a
    ``generated_at`` more than 60 seconds old or in the future.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    if payload.get("type") != "ok":
        raise ValueError("payload.type must be 'ok'")

    if not isinstance(crs, str) or not crs.strip():
        raise ValueError("crs must be a non-empty string")
    station_crs = crs.strip().upper()

    if dest is None:
        destination_crs = ""
    elif isinstance(dest, str):
        destination_crs = dest.strip().upper()
    else:
        raise ValueError("dest must be a string")

    if isinstance(now, bool) or not isinstance(now, (int, float)):
        raise ValueError("now must be Unix seconds")
    now = float(now)
    if not math.isfinite(now):
        raise ValueError("now must be finite")

    request = payload.get("request")
    if not isinstance(request, dict):
        raise ValueError("payload.request must be an object")
    station_request = request.get("station")
    if not isinstance(station_request, dict):
        raise ValueError("payload.request.station must be an object")
    resolution = station_request.get("resolution")
    if not isinstance(resolution, dict):
        raise ValueError("payload.request.station.resolution must be an object")
    if resolution.get("type") != "station":
        raise ValueError("payload.request.station.resolution must resolve to a station")
    resolved_crs = resolution.get("crs")
    if not isinstance(resolved_crs, str) or resolved_crs.strip().upper() != station_crs:
        raise ValueError("payload.request.station.resolution.crs does not match crs")
    station_name = resolution.get("name")
    if not isinstance(station_name, str) or not station_name.strip():
        raise ValueError("payload.request.station.resolution.name must be a non-empty string")

    calling_at_request = request.get("calling_at")
    if destination_crs:
        if not isinstance(calling_at_request, dict):
            raise ValueError("payload.request.calling_at must be an object")
        dest_resolution = calling_at_request.get("resolution")
        if not isinstance(dest_resolution, dict):
            raise ValueError("payload.request.calling_at.resolution must be an object")
        if dest_resolution.get("type") != "station":
            raise ValueError("payload.request.calling_at.resolution must resolve to a station")
        resolved_dest = dest_resolution.get("crs")
        if not isinstance(resolved_dest, str) or resolved_dest.strip().upper() != destination_crs:
            raise ValueError("payload.request.calling_at.resolution.crs does not match dest")
    elif calling_at_request is not None:
        raise ValueError("payload.request.calling_at must be null without dest")

    live_data = payload.get("live_data")
    if not isinstance(live_data, dict) or live_data.get("type") != "arriving":
        raise ValueError("payload.live_data.type must be 'arriving'")

    generated = _parse_datetime(payload.get("generated_at"), "payload.generated_at")
    generated_at = generated.timestamp()
    if now - generated_at >= _MAX_AGE_SECONDS:
        raise ValueError("payload.generated_at is too old")
    if generated_at - now > _MAX_AGE_SECONDS:
        raise ValueError("payload.generated_at is too far in the future")

    data = payload.get("data")
    if not isinstance(data, list):
        raise ValueError("payload.data must be a list")

    departures: List[TrainDeparture] = []
    for item in data:
        departure = _parse_departure(item, station_crs)
        if departure is not None:
            departures.append(departure)

    return TrainBoardData(
        station_name=station_name,
        station_crs=station_crs,
        departures=departures,
        messages=[],
        fetched_at=min(now, generated_at),
        mode="departures",
        error="",
        source="trainiac",
    )

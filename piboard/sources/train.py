"""
TrainSource：列车数据获取与归一化。

演示与实时来源严格隔离。家用模式首选 Trainiac，Huxley2 可单独选用。
transportapi 暂由 TrainSourceBridge 回退到旧 TrainProvider。

职责边界：
- 从外部（mock / 未来 API）获取原始数据，归一化为 TrainBoardData
- 不构造 BoardContent，不做任何渲染相关判断
- 写入 self._cached_data，满足 BaseSource 约定
"""
import datetime as dt
import logging
import math
import os
import re
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests
from sources.base import BaseSource

HUXLEY2_BASE = "https://national-rail-api.davwheat.dev"
TRAINIAC_BASE = 'https://api.traini.ac/v1/departures'
BACKOFF = (60, 120, 300, 900)
MAX_BOARD_AGE = 120
log = logging.getLogger(__name__)


def _retry_delay(value):
    if not value:
        return 0
    try:
        if value.isascii() and value.isdigit():
            return int(value[:10])
        deadline = parsedate_to_datetime(value)
        if deadline.tzinfo:
            return max(0, deadline.timestamp() - time.time())
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return 0


@dataclass(frozen=True)
class _Failure:
    reason: str
    count: int
    retry_at: float


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        if data.strip():
            self.parts.append(data.strip())

    def text(self):
        return " ".join(self.parts)


@dataclass
class TrainDeparture:
    """单条列车出发记录（归一化 schema）。"""
    destination: str                        # 终点站名，如 "Edinburgh"
    scheduled_dep: str                      # 计划时刻，"HH:MM"
    estimated_dep: str                      # 预计时刻，"HH:MM" / "On time" / "Delayed"
    platform: str                           # 站台号，"" 表示未知
    operator: str                           # 运营商，如 "LNER"
    calling_at: List[Tuple[str, str]]       # 途经站：(站名, 时刻)，如 [("Newcastle", "12:35"), ...]
    is_cancelled: bool = False
    is_bus: bool = False
    forecast_at: Optional[float] = None  # Absolute time, including date and UTC offset.


@dataclass
class TrainBoardData:
    """出发板归一化数据（TrainSource 的输出格式）。"""
    station_name: str
    station_crs: str
    departures: List[TrainDeparture]
    messages: List[str]                     # 站台公告，本轮 mock 返回 []
    fetched_at: float                       # Unix timestamp
    mode: str = "calling_at"                # calling_at | departures
    error: str = ""                         # live source failure summary, empty when OK
    source: str = ""                        # actual responding source, never a URL


def set_uk_forecast(dep, generated_at):
    """Legacy feeds give only HH:MM. Choose the closest UK date/fold."""
    estimate = dep.estimated_dep.strip()
    if not estimate or estimate.upper() == 'ON TIME':
        estimate = dep.scheduled_dep
    if dep.is_cancelled or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', estimate):
        return
    local = dt.datetime.fromtimestamp(generated_at, ZoneInfo('Europe/London'))
    hh, mm = map(int, estimate.split(':'))
    target = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    candidates = [(target + dt.timedelta(days=day)).replace(fold=fold).timestamp()
                  for day in (-1, 0, 1) for fold in (0, 1)]
    dep.forecast_at = min(candidates, key=lambda ts: abs(ts - generated_at))


class TrainSource(BaseSource):
    """
    列车数据 Source。

    transportapi 由旧 Provider 处理。一次配置对应一个实例及独立的冷却记录。
    构造时接收 config dict，与 TrainProvider 保持相同配置键名。
    """

    def __init__(self, config: dict = None, force_mock: bool = False):
        super().__init__("train", force_mock=force_mock)
        self.config = config or {}
        self._failures = {}

    def fetch(self) -> TrainBoardData:
        data_source = self.config.get("data_source", "mock")
        if data_source == "mock":
            data = self._mock_data()
        elif data_source in ('trainiac', 'huxley2'):
            data = self._live_data(data_source)
        else:
            raise NotImplementedError('Use TrainSourceBridge for other rail providers')
        self._cached_data = data
        return data

    # ------------------------------------------------------------------
    # Mock 路径
    # ------------------------------------------------------------------

    def _mock_data(self) -> TrainBoardData:
        """
        返回与旧 TrainProvider._mock_content() 语义等价的归一化数据。
        固定为 KGX → Edinburgh，LNER Azuma，4 个途经站（含时刻）。
        """
        crs = self.config.get("station_crs", "KGX").upper()
        return TrainBoardData(
            station_name="King's Cross",
            station_crs=crs,
            departures=[
                TrainDeparture(
                    destination="Edinburgh",
                    scheduled_dep="14:35",
                    estimated_dep="On time",
                    platform="9",
                    operator="LNER Azuma",
                    calling_at=[
                        ("Newcastle",          "12:35"),
                        ("Morpeth",            "12:59"),
                        ("Alnmouth (Alnwick)", "13:07"),
                        ("& Edinburgh",        "14:15"),
                    ],
                    is_cancelled=False,
                )
            ],
            messages=[],
            fetched_at=time.time(),
            mode="calling_at",
        )

    # ------------------------------------------------------------------
    # 每个端点独立冷却。定时任务仍按分钟运行，冷却中不产生请求。
    # ------------------------------------------------------------------

    def retry_after(self):
        failures = self._failures.copy()
        if not failures:
            return 0
        return max(0, math.ceil(min(f.retry_at for f in failures.values()) - time.monotonic()))

    def primary_error(self):
        failure = self._failures.get(self.config.get('data_source'))
        return failure.reason if failure else ''

    def fallback_error(self):
        failure = self._failures.get('huxley2')
        return failure.reason if failure and self.config.get('data_source') == 'trainiac' else ''

    def _live_data(self, primary):
        crs = self.config.get('station_crs', 'KGX').strip().upper()
        dest = self.config.get('destination_crs', '').strip().upper()
        if not re.fullmatch('[A-Z0-9]{3}', crs) or (dest and not re.fullmatch('[A-Z0-9]{3}', dest)):
            return self._unavailable('RAIL', 'CONFIG')
        endpoints = ('trainiac', 'huxley2') if primary == 'trainiac' else ('huxley2',)
        for name in endpoints:
            previous = self._failures.get(name)
            started = time.monotonic()
            if previous and started < previous.retry_at:
                continue
            retry = 0
            try:
                board = self._request(name, crs, dest)
            except requests.HTTPError as exc:
                reason = 'NETWORK'
                if exc.response is not None:
                    reason = f'HTTP {exc.response.status_code}'
                    retry = _retry_delay(exc.response.headers.get('Retry-After'))
            except requests.Timeout:
                reason = 'TIMEOUT'
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError, IndexError):
                reason = 'BAD DATA'
            except requests.RequestException:
                reason = 'NETWORK'
            else:
                if self._failures.pop(name, None):
                    log.info('Rail %s recovered', name)
                return board
            count = previous.count + 1 if previous else 1
            delay = BACKOFF[min(count, len(BACKOFF)) - 1]
            deadline = max(started + delay, time.monotonic() + retry)
            self._failures[name] = _Failure(reason, count, deadline)
            log.warning('Rail %s: %s; cooldown %ds', name, reason,
                        math.ceil(deadline - time.monotonic()))
        return self._unavailable(crs, self.primary_error())

    def _request(self, name, crs, dest):
        if name == 'trainiac':
            from sources.trainiac import parse_departures
            params = {'limit': 10}
            if dest:
                params['calling_at'] = dest
            resp = requests.get(f'{TRAINIAC_BASE}/{crs}', params=params, timeout=(4, 4),
                                headers={'User-Agent': 'PiBoard (personal home display)'})
            resp.raise_for_status()
            return parse_departures(resp.json(), crs, dest, time.time())
        url = self._huxley2_url(self._huxley2_base_urls()[0], crs, dest, rows=10)
        resp = requests.get(url, timeout=(2.5, 4))
        resp.raise_for_status()
        payload = resp.json()
        if (payload.get('crs') != crs or not isinstance(payload.get('locationName'), str)
                or not payload['locationName'] or payload.get('areServicesAvailable') is False):
            raise ValueError('Invalid station board')
        generated = dt.datetime.fromisoformat(payload['generatedAt'].replace('Z', '+00:00'))
        now = time.time()
        if not generated.tzinfo or not -60 <= now - generated.timestamp() < 60:
            raise ValueError('Unreliable board timestamp')

        if 'trainServices' not in payload and 'busServices' not in payload:
            raise ValueError('Missing departure lists')
        departures = []
        for key in ('trainServices', 'busServices'):
            items = payload.get(key)
            if items is None:
                continue
            if not isinstance(items, list):
                raise ValueError('Invalid services')
            for svc in items:
                if not svc.get('isSuppressed') and not svc.get('isDeparted'):
                    departures.append(self._normalize_huxley_service(svc, key == 'busServices'))
        # Merge train and bus arrays across midnight, retaining recently delayed services.
        local = generated.astimezone(ZoneInfo('Europe/London'))
        minute = local.hour * 60 + local.minute
        for dep in departures:
            set_uk_forecast(dep, generated.timestamp())
        def order(dep):
            hh, mm = map(int, dep.scheduled_dep.split(':'))
            return (hh * 60 + mm - minute + 720) % 1440
        departures.sort(key=order)

        return TrainBoardData(
            station_name=payload.get("locationName") or crs,
            station_crs=payload.get("crs") or crs,
            departures=departures,
            messages=self._normalize_messages(payload),
            fetched_at=min(now, generated.timestamp()),
            mode="departures",
            source='huxley2',
        )

    @staticmethod
    def _unavailable(crs: str, reason: str) -> TrainBoardData:
        station = crs or "RAIL"
        return TrainBoardData(
            station_name=station,
            station_crs=station,
            departures=[],
            messages=[],
            fetched_at=time.time(),
            mode="departures",
            error=reason,
        )

    def _huxley2_base_urls(self) -> List[str]:
        primary = (
            str(self.config.get("huxley2_base_url", "")).strip()
            or os.environ.get("PIBOARD_HUXLEY2_BASE_URL", "").strip()
            or HUXLEY2_BASE
        )
        return [primary.rstrip('/')]

    @staticmethod
    def _huxley2_url(base_url: str, crs: str, dest: str, rows: int = 10) -> str:
        base_url = base_url.rstrip("/")
        if dest:
            return f"{base_url}/departures/{crs}/to/{dest}/{rows}"
        return f"{base_url}/departures/{crs}/{rows}"

    @staticmethod
    def _normalize_huxley_service(svc: dict, is_bus=False) -> TrainDeparture:
        destination = svc['destination'][0]['locationName']
        if not isinstance(destination, str) or not destination or not re.fullmatch(
                r'(?:[01]\d|2[0-3]):[0-5]\d', svc['std']):
            raise ValueError('Invalid departure')
        estimate = (svc.get('etd') or '').strip()
        platform = (svc.get('platform') or '').strip()
        is_bus = is_bus or svc.get('serviceType') == 'bus' or platform.upper() == 'BUS'

        return TrainDeparture(
            destination=destination,
            scheduled_dep=svc['std'],
            estimated_dep=estimate,
            platform='' if is_bus or svc.get('platformIsHidden') else platform,
            operator=svc.get("operator") or "National Rail",
            calling_at=[],
            is_cancelled=bool(svc.get('isCancelled')) or estimate.upper() == 'CANCELLED',
            is_bus=is_bus,
        )

    @staticmethod
    def _normalize_messages(payload: dict) -> List[str]:
        messages = []
        for msg in payload.get("nrccMessages") or []:
            value = msg.get("value") if isinstance(msg, dict) else str(msg)
            if value:
                parser = _TextExtractor()
                parser.feed(str(value))
                text = parser.text() or str(value)
                messages.append(text)
        return messages

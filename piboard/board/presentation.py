"""Build localized views of immutable fetch results, without translating user text."""
import datetime as dt
import math
import time
from dataclasses import dataclass, replace
from zoneinfo import ZoneInfo

from board.content import BoardContent, BoardRow as Row
from bindings.train_to_uk import TrainToUKBinding, short_destination
from sources.train import MAX_BOARD_AGE

SOURCES = {"weather": "天气", "calendar": "日历", "train": "铁路"}
DAYS = "一二三四五六日"
WEEK = dict(zip("MON TUE WED THU FRI SAT SUN".split(), ("周" + d for d in DAYS)))
WIND = dict(zip("N NE E SE S SW W NW".split(), "北 东北 东 东南 南 西南 西 西北".split()))
CONDITIONS = {
    "clear sky": "晴", "mainly clear": "晴间多云", "partly cloudy": "局部多云",
    "few clouds": "少云", "scattered clouds": "多云", "broken clouds": "多云",
    "overcast": "阴", "overcast clouds": "阴", "fog": "雾", "rime fog": "雾凇",
    "light drizzle": "零星小雨", "drizzle": "毛毛雨", "heavy drizzle": "较强细雨",
    "freezing drizzle": "冻细雨", "heavy freezing drizzle": "强冻细雨",
    "light rain": "小雨", "rain": "雨", "moderate rain": "中雨", "heavy rain": "大雨",
    "freezing rain": "冻雨", "heavy freezing rain": "强冻雨", "snow grains": "米雪",
    "light snow": "小雪", "snow": "雪", "heavy snow": "大雪", "rain showers": "阵雨",
    "heavy showers": "强阵雨", "violent showers": "暴雨", "snow showers": "阵雪",
    "heavy snow showers": "强阵雪", "thunderstorm": "雷雨", "thunderstorm hail": "雷雨伴冰雹",
    "heavy thunderstorm hail": "强雷雨伴冰雹", "haze": "霾", "mist": "薄雾",
}
HEALTH = {
    "MOCK": ("演示数据", "DEMO", "orange"),
    "WAIT": ("等待更新", "WAITING", "orange"),
    "ERROR": ("更新失败", "UPDATE FAILED", "red"),
    "STALE": ("数据已过期", "STALE", "orange"),
    "LIVE": ("已更新", "LIVE", "green"),
}


def source_health(providers, now):
    """Only source states and last-success times may leave the device."""
    result = {}
    for key in SOURCES:
        p = providers.get(key)
        if p is None:
            continue
        c = getattr(p, "_cached_content", None)
        cfg = getattr(p, "config", {})
        demo = ((key == "calendar" and not cfg.get("ical_url", "").strip()) or
                (key == "train" and cfg.get("data_source", "mock") == "mock"))
        last = getattr(p, "last_success", None)
        if c and not c.source_error:
            last = getattr(c.payload, "fetched_at", None) or last
        if getattr(p, "refresh_failed", False) or (c and c.source_error):
            state = "ERROR"
        elif demo or (c and c.demo):
            state = "MOCK"
        elif not c or not last:
            state = "WAIT"
        elif now >= (c.expires_at or last + p.get_refresh_interval()):
            state = "STALE"
        else:
            state = "LIVE"
        result[key] = {"state": state, "updated": last if state != "MOCK" else None}
    return result


def _date(day):
    return f"{day.month}月{day.day}日 周{DAYS[day.weekday()]}"


def _duration(minutes):
    hours, mins = divmod(minutes, 60)
    return (f"{hours}小时" if hours else "") + (f"{mins}分钟" if mins else "")


@dataclass
class Entry:
    day: dt.date
    event: object
    ongoing: bool
    minutes: int

    def labels(self, today, zh):
        offset = (self.day - today).days
        if offset == 0:
            day = "今天" if zh else "TODAY"
        elif offset == 1:
            day = "明天" if zh else "TOMORROW"
        else:
            day = _date(self.day) if zh else self.day.strftime("%d %b").upper()
        when = self.event.time_str if self.event.start_at else ("全天" if zh else "ALL DAY")
        if self.ongoing:
            detail = "进行中" if zh else "IN PROGRESS"
        elif self.minutes and offset == 0:
            detail = _duration(self.minutes) + "后" if zh else f"IN {self.minutes} MIN"
        elif self.minutes:
            detail = _duration(self.minutes) if zh else f"{self.minutes} MIN"
        else:
            detail = ""
        return day, when, " ".join(self.event.summary.split()), detail


def _agenda(raw, now):
    today = dt.date.fromtimestamp(now)
    entries = []
    for event in sorted(raw.events, key=lambda e: (e.event_date, e.start_at.timestamp() if e.start_at else -1)):
        day = event.event_date
        if event.start_at is None:
            if day >= today:
                entries.append(Entry(day, event, False, 0))
            continue
        start = event.start_at.timestamp()
        end = event.end_at.timestamp() if event.end_at else start
        if max(start, end) <= now:
            continue
        minutes = math.ceil(((start - now) if day == today else (end - start)) / 60)
        entries.append(Entry(max(day, today), event, start <= now, max(0, minutes)))
    focus = next((e for e in entries if e.event.start_at or e.day != today), entries[0] if entries else None)
    return entries, focus


def _calendar(c, raw, now):
    agenda, focus = _agenda(raw, now)
    today = dt.date.fromtimestamp(now)
    rows, section = [], None
    for entry in agenda:
        day, when, name, detail = entry.labels(today, True)
        if section != day:
            section = day
            rows.append(Row(day, section=True))
        if entry is not focus and not entry.ongoing and entry.event.start_at:
            start, end = entry.event.start_at, entry.event.end_at
            detail = _duration(max(0, int((end.timestamp() - start.timestamp()) // 60))) if end else ""
        rows.append(Row(when + "  " + name, detail, highlight=entry is focus))
    day, when, title, _ = focus.labels(today, True) if focus else ("", "", "暂无后续安排", "")
    return replace(c, header_right=_date(today), subtitle=title, subtitle_color="white",
                   page_label=f"{day} {when}".strip(), rows=rows, ticker=None, footer="", status_text="")


def _condition(raw):
    return CONDITIONS.get(raw.description.lower(), raw.description)


def _city(raw):
    return {"BEIJING": "北京", "SHANGHAI": "上海", "CURRENT LOCATION": "当前位置"}.get(
        raw.city.upper(), raw.city)


def _weather(c, raw):
    unit = raw.unit_sym
    rows = [Row("体感温度", f"{raw.feels_like}{unit}", highlight=True)]
    if raw.forecast:
        _, hi, lo = raw.forecast[0]
        rows.append(Row("今日低温 / 高温", f"{lo} / {hi}"))
    wind = WIND.get(raw.wind_dir.upper(), raw.wind_dir)
    rows.extend([Row(wind + "风", raw.wind_speed_str.upper()), Row("相对湿度", f"{raw.humidity}%")])
    if 0 < raw.visibility_km < 10:
        rows.append(Row("能见度", f"{raw.visibility_km} KM", right_color="orange"))
    uv = {"High": "高", "Very High": "很高", "Extreme": "极高"}.get(raw.uv_label)
    if uv:
        rows.append(Row("紫外线", uv, right_color="orange"))
    if len(raw.forecast) > 1:
        rows.append(Row("FORECAST", "低温 / 高温", section=True))
        rows.extend(Row(WEEK.get(day.upper(), day), f"{lo} / {hi}") for day, hi, lo in raw.forecast[1:])
    elif c.footer == "OpenWeather" and len(c.rows) > 4:
        rows.append(Row("FORECAST", "正午预报", section=True))
        rows.extend(replace(r, left=WEEK.get(r.left.upper(), r.left)) for r in c.rows[4:])
    return replace(c, title=f"{raw.temperature}{unit}", subtitle=_condition(raw),
                   subtitle_color="white", page_label=_city(raw), rows=rows, ticker=None, status_text="")


def _service(dep):
    value = dep.estimated_dep.strip().upper()
    if dep.is_cancelled or "CANCEL" in value:
        return "已取消", "red"
    if "DELAY" in value:
        return "晚点", "orange"
    if value == "ON TIME":
        return "准点", "green"
    return ("预计 " + value if value else "时间待定"), "orange"


def _upcoming(raw, now):
    # A fresh feed can still list a bus whose predicted minute has passed.
    # Keep delayed trains with a future prediction, and explicit cancellations.
    if not raw or raw.mode != 'departures':
        return raw
    minute = int(now // 60) * 60
    deps = [d for d in raw.departures if d.forecast_at is None or d.forecast_at >= minute]
    return raw if len(deps) == len(raw.departures) else replace(raw, departures=deps)


def _rail(c, raw):
    if raw.error:
        return replace(c, title="铁路暂不可用", subtitle=raw.station_crs, page_label='自动重试',
                       rows=[], footer="", ticker=None)
    if not raw.departures:
        return replace(c, title="暂无车次", page_label=raw.station_crs, rows=[], status_text="稍后再查")
    if raw.mode == "calling_at":
        labels = {"OPERATOR": "运营商", "PLATFORM": "站台", "FORMED OF": "编组",
                  "SERVICE": "服务", "UPDATED": "更新"}
        return replace(c, subtitle="沿途停靠", rows=[replace(r, left=labels.get(r.left, r.left)) for r in c.rows],
                       ticker=None)
    dep = raw.departures[0]
    label, color = _service(dep)
    rows = []
    if raw.messages:
        rows.append(Row("有铁路公告", "见下方", "orange", "orange"))
    for later in raw.departures[1:10]:
        status, tint = _service(later)
        name = ('巴士 ' if later.is_bus else '') + short_destination(later.destination)
        rows.append(Row(name, later.scheduled_dep + ' ' + status, right_color=tint))
    return replace(c, subtitle=f"{dep.scheduled_dep} UK  {label}", subtitle_color=color,
                   page_label='替代巴士' if dep.is_bus else (f"站台 {dep.platform}" if dep.platform else raw.station_crs),
                   rows=rows or [Row("暂无后续车次")], status_text="",
                   ticker=" ".join(raw.messages) or None)


def _rail_snapshot(c, raw, zh, now, label):
    """A failed update can retain scheduled times, never an old live prediction."""
    if (not raw or not raw.departures or not 0 <= now - raw.fetched_at < MAX_BOARD_AGE):
        return BoardContent(header_left='RAIL', title='铁路暂不可用' if zh else 'NO LIVE DATA',
                            subtitle=getattr(raw, 'station_crs', ''),
                            page_label='自动重试' if zh else 'RETRYING',
                            status_text=label, status_color='orange', template='info', provider_id='train')
    stamp = dt.datetime.fromtimestamp(raw.fetched_at, ZoneInfo('Europe/London')).strftime('%H:%M')
    first = raw.departures[0]
    bus = '巴士' if zh else 'BUS'
    def schedule(dep):
        if dep.is_cancelled:
            return dep.scheduled_dep + (' 已取消' if zh else ' CANCELLED')
        return dep.scheduled_dep + ' UK'
    rows = [Row((bus + ' ' if dep.is_bus else '') + short_destination(dep.destination), schedule(dep),
                right_color='red' if dep.is_cancelled else 'dim') for dep in raw.departures[1:10]]
    return replace(c, header_left='已过期 RAIL' if zh else 'STALE RAIL', header_color='orange',
                   subtitle=('计划 ' if zh else 'SCHED ') + schedule(first), subtitle_color='orange',
                   page_label=bus if first.is_bus else raw.station_crs, rows=rows, ticker=None,
                   footer='仅供参考' if zh else 'SCHEDULE ONLY',
                   status_text=label + ' / ' + stamp + ' UK', status_color='orange', payload=None)


def overview(providers, health, now, zh):
    today = dt.date.fromtimestamp(now)
    rows, alerts, demos = [], [], []
    for key, info in health.items():
        state = info["state"]
        name = SOURCES[key] if zh else key.upper()
        if state == "MOCK":
            demos.append(name)
        elif state != "LIVE":
            alerts.append((name + (" " + HEALTH[state][0] if zh else " " + HEALTH[state][1]), state))
    def live(key):
        if health.get(key, {}).get("state") == "LIVE":
            return providers[key].get_content().payload

    calendar, weather, train = live("calendar"), live("weather"), _upcoming(live("train"), now)
    agenda, focus = _agenda(calendar, now) if calendar else ([], None)
    if focus:
        day, when, subtitle, detail = focus.labels(today, zh)
        page = day + " " + when
        is_now = focus.ongoing or (focus.day == today and not focus.event.start_at)
        rows.append(Row("NOW" if is_now else "NEXT", detail or page,
                        right_color="white", highlight=True))
    else:
        subtitle = ("暂无后续安排" if zh else "NO UPCOMING EVENTS") if calendar else ""
        page = ""
    if weather:
        rows.append(Row("WEATHER", _city(weather) if zh else weather.city, section=True))
        rows.append(Row(f"{weather.temperature}{weather.unit_sym}  " +
                        (_condition(weather) if zh else weather.description),
                        ("体感 " if zh else "FEELS ") + f"{weather.feels_like}{weather.unit_sym}"))
        if weather.forecast:
            _, hi, lo = weather.forecast[0]
            rows.append(Row("今日低温 / 高温" if zh else "LOW / HIGH", f"{lo} / {hi}"))
    remaining = [e for e in agenda if e is not focus]
    if remaining:
        rows.append(Row("SCHEDULE", section=True))
        for entry in remaining[:3]:
            day, when, name, _ = entry.labels(today, zh)
            rows.append(Row(when + "  " + name, day))
    if train and train.departures:
        dep = train.departures[0]
        label, color = _service(dep)
        if not zh:
            label = "CANCELLED" if dep.is_cancelled else dep.estimated_dep or "TIME UNKNOWN"
            if ":" in label:
                label = "EXP " + label + " UK"
        prefix = ('巴士 ' if zh else 'BUS ') if dep.is_bus else ''
        rows.extend([Row("RAIL", train.station_crs, section=True),
                     Row(prefix + short_destination(dep.destination), dep.scheduled_dep + " UK", right_color=color),
                     Row(label, left_color=color)])
    alerts.sort(key=lambda a: ("ERROR", "STALE", "WAIT").index(a[1]))
    if alerts:
        status = alerts[0][0]
        if len(alerts) > 1:
            status += f"  +{len(alerts)-1}"
            lead = 1 if focus else 0
            rows[lead:lead] = [Row(text, left_color=HEALTH[state][2]) for text, state in alerts[1:]]
        color = HEALTH[alerts[0][1]][2]
    elif any(h["state"] == "LIVE" for h in health.values()):
        status, color = ("实时来源已更新" if zh else "LIVE"), "green"
    else:
        status, color = ("暂无实时数据" if zh else "NO LIVE DATA"), "dim"
    return BoardContent(header_left=("ALERT" if color == "red" else "OVERVIEW"),
                        header_color=color if alerts else "amber", header_right=_date(today) if zh else today.strftime("%a %d %b").upper(),
                        title_clock_format="%H:%M", subtitle=subtitle, subtitle_color="white",
                        page_label=page, rows=rows, template="info", provider_id="mock:overview",
                        footer=(("演示 " if zh else "DEMO ") + " / ".join(demos)) if demos else "",
                        status_text=status, status_color=color)


def present(key, providers, language, now, overview_rail=True):
    zh = language != "en"
    c = providers[key].get_content()
    health = source_health(providers, now)
    if key == "mock":
        preset = c.provider_id.partition(":")[2] or "overview"
        if preset == "overview":
            if not overview_rail:
                health.pop("train", None)
            return overview(providers, health, now, zh)
        if preset in providers:
            key, c = preset, providers[preset].get_content()
        else:
            return replace(c, header_left="DEMO", status_text="演示数据" if zh else "DEMO", status_color="orange")
    if (key == "custom" and not any((c.rows, c.ticker, c.footer, c.header_left, c.header_right))
            and c.title in ("", "PiBoard") and c.subtitle in ("", "Custom Display")
            and c.status_text in ("", "OK")):
        return replace(c, header_left="CUSTOM", subtitle="暂无内容" if zh else "NO CONTENT",
                       status_text="请在控制台编辑" if zh else "EDIT IN WEB CONSOLE", status_color="dim")
    if key not in health:
        return c
    info = health[key]
    state = info["state"]
    label = HEALTH[state][0 if zh else 1]
    color = HEALTH[state][2]
    if not getattr(providers[key], "_cached_content", None):
        return BoardContent(header_left=key.upper(), title=label, title_color=color, status_text="",
                            status_color=color, provider_id=key)
    raw = c.payload
    if key == 'train' and raw:
        raw = _upcoming(raw, now)
        if raw is not c.payload:
            c = TrainToUKBinding().transform(raw)
    if key == 'train' and state in ('STALE', 'ERROR') and not c.source_error:
        return _rail_snapshot(c, raw, zh, now, label)
    if zh and raw:
        if key == "calendar":
            c = _calendar(c, raw, now)
        elif key == "weather":
            c = _weather(c, raw)
        elif key == "train":
            c = _rail(c, raw)
    if state != "LIVE":
        if state in ("ERROR", "STALE") and info["updated"]:
            age = max(0, int((now - info["updated"]) // 60))
            label += f" · {age}分钟前" if zh else f" · {age}M AGO"
        if key == "calendar" and state != "MOCK":
            c = replace(c, subtitle="暂无可靠日程" if zh else "SCHEDULE UNAVAILABLE",
                        page_label="", rows=[], ticker=None, footer="")
        tag = "DEMO" if state == "MOCK" else (HEALTH[state][0] if zh else state)
        return replace(c, header_left=tag + " " + c.header_left, header_color=color,
                       status_text=label, status_color=color, footer="" if c.source_error else c.footer)
    if zh and not c.status_text:
        updated = dt.datetime.fromtimestamp(info["updated"]).strftime("%H:%M")
        return replace(c, status_text=f"{updated} 更新", status_color="dim")
    return c


class DisplayProvider:
    """View adapter shared by all layouts. Avoid rebuilding text on animation frames."""
    def __init__(self, key, providers, language, overview_rail=True):
        self.overview_rail = overview_rail
        self.provider_id = key
        self.providers = providers
        self.language = language
        self._stamp = None
        self._inputs = ()

    def get_content(self):
        now = time.time()
        inputs = tuple(getattr(p, "_cached_content", None) for p in self.providers.values())
        stamp = (int(now // 60), tuple((id(c), getattr(p, "refresh_failed", False),
                                       bool(c and c.expires_at and now >= c.expires_at),
                                       bool(c and c.provider_id == 'train' and c.payload and
                                            now >= c.payload.fetched_at + MAX_BOARD_AGE))
                                      for p, c in zip(self.providers.values(), inputs)))
        if stamp != self._stamp:
            self._view = present(self.provider_id, self.providers, self.language, now, self.overview_rail)
            self._inputs = inputs  # Keep cache identities valid until the next view.
            self._stamp = stamp
        return self._view

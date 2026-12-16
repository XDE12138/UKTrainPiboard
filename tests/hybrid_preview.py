"""Render deterministic PiBoard specimens without network, saved config or personal events."""
import datetime as dt
import os
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "piboard"))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
from bindings.calendar_to_uk import CalendarToUKBinding
from bindings.train_to_uk import TrainToUKBinding
from bindings.weather_to_uk import WeatherToUKBinding
from board.presentation import present
from providers.calendar_bridge import CalendarSourceBridge
from providers.train_bridge import TrainSourceBridge
from providers.weather_bridge import WeatherSourceBridge
from providers.mock import MockProvider
from providers.custom import CustomProvider
from sources.calendar import CalendarEvent, CalendarSchedule
from sources.train import TrainBoardData, TrainDeparture
from sources.weather import WeatherObservation

NOW = dt.datetime(2026, 12, 14, 8, 35)


def fixture():
    providers = {
        "mock": MockProvider(), "calendar": CalendarSourceBridge({"ical_url": "fixture"}),
        "train": TrainSourceBridge({"data_source": "huxley2"}),
        "weather": WeatherSourceBridge(), "custom": CustomProvider(),
    }
    providers["custom"].fetch()
    events = []
    for day, hour, minute, duration, name in [
        (0, 9, 0, 60, "项目进度讨论"), (0, 14, 0, 45, "需求方案评审"),
        (0, 18, 30, 90, "健身"), (1, 10, 0, 60, "Design review"), (1, 19, 0, 120, "朋友聚餐")]:
        start = NOW.replace(hour=hour, minute=minute) + dt.timedelta(days=day)
        end = start + dt.timedelta(minutes=duration)
        events.append(CalendarEvent(start.date(), start, start.strftime("%H:%M"), name,
                                    f"{duration}M", end, end.strftime("%H:%M")))
    schedule = CalendarSchedule(NOW.date(), events, NOW.timestamp() - 60, "ICAL")
    weather = WeatherObservation(-3, -7, "Partly Cloudy", 32, "NW", "16km/h", 15, "Low",
                                 [("Mon", "5°C", "-6°C"), ("Tue", "6°C", "-5°C"),
                                  ("Wed", "8°C", "-3°C"), ("Thu", "2°C", "-6°C")],
                                 "Beijing", "°C", NOW.timestamp() - 120)
    rail = TrainBoardData("Birmingham New Street", "BHM", [
        TrainDeparture(name, scheduled, status, "5", "Example", [], status == "Cancelled")
        for name, scheduled, status in [
            ("London Euston", "00:45", "01:00"), ("Manchester", "01:10", "On time"),
            ("Liverpool", "01:15", "Cancelled"), ("Edinburgh", "01:30", "Delayed"),
            ("Coventry", "01:45", "01:55")]], [], NOW.timestamp()-10, "departures")
    for key, content in [("calendar", CalendarToUKBinding().transform(schedule)),
                         ("weather", WeatherToUKBinding().transform(weather)),
                         ("train", TrainToUKBinding().transform(rail))]:
        providers[key]._cached_content = content
    return providers


def export(out):
    import pygame
    from board.board_renderer import BoardRenderer
    from config import COLORS
    from apps.system_status.app import SystemStatusApp

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    out.mkdir(parents=True, exist_ok=True)
    pygame.init()
    pygame.display.set_mode((1, 1))
    providers = fixture()
    renderer = BoardRenderer(COLORS)
    with patch("board.board_renderer._dt.datetime", Clock):
        sheet = pygame.Surface((600 * 3 + 32, 1024))
        sheet.fill((50, 42, 33))
        for i, key in enumerate(["mock", "weather", "calendar", "train", "custom", "system", "alarm", "english"]):
            surface = pygame.Surface((600, 1024))
            if key == "system":
                with patch("time.time", return_value=NOW.timestamp()):
                    SystemStatusApp(providers).render(surface, 0)
            else:
                providers["train"].refresh_failed = key == "alarm"
                content = present("mock" if key in ("alarm", "english") else key, providers,
                                  "en" if key == "english" else "hybrid", NOW.timestamp())
                renderer.render(surface, content)
            pygame.image.save(surface, str(out / (("overview" if key == "mock" else key) + ".png")))
            if i < 3:
                sheet.blit(surface, (i * 616, 0))
        pygame.image.save(sheet, str(out / "preview.png"))
    pygame.quit()


if __name__ == "__main__":
    export(ROOT / "piboard/review_artifacts/hybrid")

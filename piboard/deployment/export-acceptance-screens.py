#!/usr/bin/env python3
"""Render hybrid acceptance screenshots offscreen on the Pi.

This is a release-evidence helper, not a runtime feature. It renders the five
current board pages with safe example configs and writes PNG files. By default
files go to a newly created ignored directory under .visual-review/ so tracked
artifacts are never overwritten accidentally.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import uuid
from pathlib import Path


APP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_ROOT.parent
VISUAL_REVIEW_ROOT = REPO_ROOT / ".visual-review"
sys.path.insert(0, str(APP_ROOT))


SAFE_CONFIGS = {
    "mock": {
        "preset": "overview",
        "cycle_presets": ["overview", "train", "weather", "calendar"],
        "refresh_interval_sec": 20,
    },
    "train": {
        "station_crs": "KGX",
        "destination_crs": "",
        "api_key": "",
        "data_source": "mock",
    },
    "weather": {
        "location_mode": "manual",
        "city": "London",
        "latitude": "",
        "longitude": "",
        "api_key": "",
        "units": "metric",
    },
    "calendar": {
        "ical_url": "",
        "lookahead_days": 3,
    },
    "custom": {
        "header_left": "",
        "header_right": "",
        "title": "PiBoard",
        "subtitle": "Custom Display",
        "rows": [],
        "footer": "",
        "status_text": "OK",
        "status_color": "green",
        "ticker": "",
    },
}


def default_output_dir() -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    return VISUAL_REVIEW_ROOT / f"pi-acceptance-{stamp}-{uuid.uuid4().hex[:8]}"


def prepare_output_dir(raw_dir=None) -> Path:
    if raw_dir is None:
        for _attempt in range(5):
            out_dir = default_output_dir()
            try:
                out_dir.mkdir(parents=True, exist_ok=False)
                return out_dir
            except FileExistsError:
                continue
        raise RuntimeError("Could not create a new acceptance output directory")
    out_dir = Path(raw_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def _printable_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT.resolve()))
    except ValueError:
        return path.name


def render_page(pygame_module, renderer, content, out_path: Path, size):
    surface = pygame_module.Surface(size)
    renderer.render(surface, content, ticker_offset=0, rows_scroll_offset=0)
    pygame_module.image.save(surface, str(out_path))
    print(_printable_path(out_path))


def render_screens(out_dir: Path) -> int:
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

    import pygame
    from board.presentation import present
    from board.board_renderer import BoardRenderer
    from config import COLORS, PORTRAIT_HEIGHT, PORTRAIT_WIDTH
    from providers.calendar_bridge import CalendarSourceBridge
    from providers.custom import CustomProvider
    from providers.mock import MockProvider
    from providers.train_bridge import TrainSourceBridge
    from providers.weather_bridge import WeatherSourceBridge

    def provider_content(provider):
        content = provider.fetch()
        provider._cached_content = content
        return content

    pygame.display.init()
    pygame.display.set_mode((1, 1))

    train = TrainSourceBridge(config=dict(SAFE_CONFIGS["train"]))
    weather = WeatherSourceBridge(config=dict(SAFE_CONFIGS["weather"]))
    calendar = CalendarSourceBridge(config=dict(SAFE_CONFIGS["calendar"]))
    custom = CustomProvider(config=dict(SAFE_CONFIGS["custom"]))
    mock = MockProvider(config=dict(SAFE_CONFIGS["mock"]))

    providers = {"train": train, "weather": weather, "calendar": calendar,
                 "custom": custom, "mock": mock}
    mock.set_linked_train_provider(train)
    mock.set_linked_weather_provider(weather)
    mock.set_linked_calendar_provider(calendar)
    for provider in providers.values():
        provider_content(provider)
    now = time.time()
    pages = {("overview" if key == "mock" else key): present(key, providers, "hybrid", now)
             for key in providers}

    renderer = BoardRenderer(COLORS)
    for name, content in pages.items():
        render_page(pygame, renderer, content, out_dir / f"{name}.png",
                    (PORTRAIT_WIDTH, PORTRAIT_HEIGHT))

    pygame.quit()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        default=None,
        help="Output directory; default creates a new directory under .visual-review/",
    )
    args = parser.parse_args()
    out_dir = prepare_output_dir(args.out_dir)
    return render_screens(out_dir)


if __name__ == "__main__":
    raise SystemExit(main())

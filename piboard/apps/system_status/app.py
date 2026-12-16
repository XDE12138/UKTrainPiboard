"""Low-frequency view of the same source health as the console."""
import time
import pygame

from apps.base import BaseApp
from board.board_renderer import BoardRenderer
from board.content import BoardContent, BoardRow
from board.presentation import HEALTH, SOURCES, source_health
from config import COLORS
from state import app_state


class SystemStatusApp(BaseApp):
    def __init__(self, providers=None):
        self.providers = providers or {}
        self._surfaces = []
        self._surface_size = None
        self._next = 0

    def on_activate(self):
        self._surface_size = None
        app_state.set_dirty(True)

    def on_state_changed(self, layout_id, slots, settings):
        self._surface_size = None

    def is_animating(self):
        return False

    def next_render_ms(self, now_ms):
        return self._next

    def render(self, screen, dt):
        now = time.time()
        zh = app_state.get_app_settings("uk_station").get("language") != "en"
        health = source_health(self.providers, now)
        rows = []
        for key, info in health.items():
            label, english, color = HEALTH[info["state"]]
            updated = info["updated"]
            stamp = time.strftime("%H:%M", time.localtime(updated)) if updated else ""
            rows.append(BoardRow(SOURCES[key] if zh else key.upper(),
                                 ((label if zh else english) + " " + stamp).strip(), right_color=color))
        failed = sum(item["state"] in ("ERROR", "STALE") for item in health.values())
        title = ("数据异常" if zh else "ALERT") if failed else ("数据来源" if zh else "SOURCES")
        content = BoardContent(header_left="SYSTEM", header_right_clock_format="%H:%M",
                               title=title, title_color="orange" if failed else "amber",
                               subtitle="状态与上次成功时间" if zh else "STATUS / LAST SUCCESS",
                               rows=rows, footer="PIBOARD", status_text="", template="info")
        surface = pygame.Surface(screen.get_size())
        BoardRenderer(COLORS).render(surface, content)
        self._surface_size = screen.get_size()
        self._surfaces = [(surface, (0, 0))]
        screen.blit(surface, (0, 0))
        self._next = pygame.time.get_ticks() + 10000

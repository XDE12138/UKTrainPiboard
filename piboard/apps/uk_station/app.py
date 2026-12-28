"""
UKStationApp：将现有 layouts/ + providers/ 渲染体系包装为 BaseApp。

本轮是薄包装层：
- board/ / layouts/ / providers/ 内部逻辑完全不动。
- on_state_changed() 直接移植自 Renderer._switch_layout()，行为等价。
- is_animating() 修正了 Renderer._is_animating() 的缺陷：
    原实现只检测 hasattr(layout, '_anim')，DualLayout 用 _anims 列表
    未被覆盖，CarouselLayout 的独立 _transition 也未被覆盖。
    本实现正确区分三种 layout。
"""
import pygame
import logging
import math
import time
from typing import Dict, List, Optional
from apps.base import BaseApp
from board.presentation import DisplayProvider
from layouts.base import BaseLayout
from providers.base import BaseProvider
from sources.train import MAX_BOARD_AGE
from config import COLOR_THEMES, COLORS

log = logging.getLogger(__name__)


def _check_anim_controller(anim) -> bool:
    """检测一个 AnimationController 是否有活跃动画。"""
    if not getattr(anim, "enabled", True):
        return False
    if anim.ticker._running:
        return True
    if anim.page_flip._flipping:
        return True
    if anim.transition.is_active:
        return True
    return False


class UKStationApp(BaseApp):

    def __init__(
        self,
        layouts: Dict[str, BaseLayout],
        providers: Dict[str, BaseProvider],
        initial_layout: str,
        initial_slots: List[str],
        initial_app_settings: dict,
    ):
        # 只保存 class 引用，实例由 on_state_changed() 按需重建
        # （与原 Renderer._switch_layout() 的行为保持一致）
        self._layout_classes: Dict[str, type] = {
            lid: type(l) for lid, l in layouts.items()
        }
        self._providers: Dict[str, BaseProvider] = providers
        self._current_layout: BaseLayout = None
        self._current_slots: List[str] = []
        self._next_clock_render_ms: Optional[int] = None

        # 用初始状态完成第一次 layout 建立
        self.on_state_changed(initial_layout, initial_slots, initial_app_settings)

    # ------------------------------------------------------------------
    # BaseApp 接口
    # ------------------------------------------------------------------

    def render(self, screen: pygame.Surface, dt: float) -> None:
        if self._current_layout is None:
            screen.fill((8, 8, 8))
            return
        providers = self._active_providers()
        # The host clears its dirty bit after drawing. Preserve the pre-draw
        # state so a publication or expiry during this frame cannot be lost.
        self._drawn_rail = self._rail_stamp(providers)
        self._current_layout.render(screen, providers)
        self._schedule_next_clock_render(providers)

    def is_animating(self) -> bool:
        """
        区分三种 layout 的动画属性：

        SingleLayout  → _anim (AnimationController)，无 _anims，无独立 _transition
        DualLayout    → _anims (list of AnimationController)，无 _anim
        CarouselLayout → _anim (AnimationController) + 独立 _transition
                         (ContentTransitionAnimation，负责 provider 切换过渡)

        检测顺序：_anims 优先（DualLayout），其次 _transition（CarouselLayout），
        最后 _anim（SingleLayout）。
        """
        layout = self._current_layout
        if layout is None:
            return False

        # DualLayout：_anims 列表
        if hasattr(layout, '_anims'):
            return any(_check_anim_controller(a) for a in layout._anims)

        # CarouselLayout：_anim + 独立 _transition
        if hasattr(layout, '_transition'):
            anim_active = (_check_anim_controller(layout._anim)
                           if hasattr(layout, '_anim') else False)
            return anim_active or layout._transition.is_active

        # SingleLayout：只有 _anim
        if hasattr(layout, '_anim'):
            return _check_anim_controller(layout._anim)

        return False

    def next_render_ms(self, now_ms: int) -> Optional[int]:
        """让支持低频动态的 layout 在 animations=false 时唤醒 Host。"""
        if self._current_layout is None:
            return None

        providers = self._active_providers()
        if self._drawn_rail is not None and self._drawn_rail != self._rail_stamp(providers):
            return now_ms
        next_times = []
        layout = self._current_layout
        controllers = getattr(layout, "_anims", [])
        if hasattr(layout, "_anim"):
            controllers = [layout._anim]
        for anim in controllers:
            page = anim.page_flip
            if page._total_pages > 1 and not page._flipping:
                next_times.append(page._last_page_time + page.interval_ms + 1)
        layout_next = self._current_layout.next_render_ms(providers, now_ms)
        if layout_next is not None:
            next_times.append(layout_next)

        if self._has_render_clock(providers):
            if self._next_clock_render_ms is None:
                self._schedule_next_clock_render(providers, now_ms)
            if self._next_clock_render_ms is not None:
                next_times.append(self._next_clock_render_ms)
        else:
            self._next_clock_render_ms = None

        return min(next_times) if next_times else None

    def on_state_changed(self, layout_id: str, slots: List[str],
                         app_settings: dict) -> None:
        """
        移植自 Renderer._switch_layout()，行为完全等价：
        重建 layout 实例以应用新颜色 / 动画设置，并注入当前 providers。

        app_settings 包含主题、动画、语言与概览铁路开关，
        不包含 device_settings（brightness, orientation）。
        """
        colors = COLOR_THEMES.get(app_settings.get("color_theme", "amber"), COLORS)
        anim_enabled = app_settings.get("animations_enabled", True)

        LayoutClass = self._layout_classes.get(layout_id)
        if LayoutClass is None:
            log.warning(f"Layout '{layout_id}' not found, fallback to single")
            LayoutClass = self._layout_classes.get("single")
        if LayoutClass is None:
            log.error("No layouts registered, cannot render")
            return

        new_layout = LayoutClass(colors=colors, animations_enabled=anim_enabled)
        self._display = [
            DisplayProvider(s, self._providers, app_settings.get("language", "hybrid"),
                            app_settings.get("overview_rail", True))
            for s in slots if s in self._providers
        ]
        providers = self._display
        new_layout.on_providers_changed(providers)

        self._current_layout = new_layout
        self._current_slots = list(slots)
        self._next_clock_render_ms = None
        self._drawn_rail = None
        log.info(f"UKStationApp: layout='{layout_id}', slots={slots}")

    def _active_providers(self) -> List[DisplayProvider]:
        return getattr(self, "_display", [])

    def _rail_stamp(self, providers):
        if not any(p.provider_id in ('train', 'mock') for p in providers):
            return None
        train = self._providers.get('train')
        c = getattr(train, '_cached_content', None)
        now = time.time()
        return (id(c), getattr(train, 'refresh_failed', False), int(now // 60),
                bool(c and c.expires_at and now >= c.expires_at),
                bool(c and c.payload and now >= c.payload.fetched_at + MAX_BOARD_AGE))

    def _has_render_clock(self, providers: List[DisplayProvider]) -> bool:
        for provider in providers:
            if provider.provider_id in ("mock", "calendar", "weather", "train"):
                return True
            content = provider.get_content()
            if (getattr(content, "header_left_clock_format", None)
                    or getattr(content, "header_right_clock_format", None)
                    or getattr(content, "title_clock_format", None)):
                return True
        return False

    def _schedule_next_clock_render(self, providers: List[DisplayProvider],
                                    now_ms: Optional[int] = None):
        if not self._has_render_clock(providers):
            self._next_clock_render_ms = None
            return

        if now_ms is None:
            now_ms = pygame.time.get_ticks()
        now = time.time()
        seconds_to_next_minute = 60.0 - (now % 60.0)
        delay_ms = max(250, int(seconds_to_next_minute * 1000))
        # A static layout may otherwise keep a train prediction until the next
        # wall-clock minute. Wake at both the stale and removal boundaries.
        if any(p.provider_id in ('train', 'mock') for p in providers):
            rail = getattr(self._providers.get('train'), '_cached_content', None)
            if rail and rail.payload and not (rail.demo or rail.source_error):
                for deadline in (rail.expires_at, rail.payload.fetched_at + MAX_BOARD_AGE):
                    if deadline and deadline > now:
                        delay_ms = min(delay_ms, math.ceil((deadline - now) * 1000))
        self._next_clock_render_ms = now_ms + delay_ms

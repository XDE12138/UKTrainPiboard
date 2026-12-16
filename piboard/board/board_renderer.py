"""
板面渲染器：把 BoardContent 画到 pygame.Surface。

布局（从上到下，portrait-first）：
  顶部栏     8%   header_left / header_right       MEDIUM
  标题区 约 17%   title / subtitle / page_label     LARGE / SMALL
  内容行   余量   rows（左右两列，自动行高）          SMALL
  底部区按实际来源、状态、ticker 和车厢行计算
"""
import pygame
import datetime as _dt
from dataclasses import replace
from typing import Optional, Tuple
from board.content import BoardContent
from board.dot_font import (
    render_text, render_text_right_aligned, measure_text, fit_text,
    FontSize, normalize_text
)


# ---------------------------------------------------------------------------
# 颜色解析
# ---------------------------------------------------------------------------
def _resolve_color(color_name: str, theme_colors: dict) -> Tuple[int, int, int]:
    return theme_colors.get(color_name, theme_colors.get("amber", (255, 149, 0)))


# ---------------------------------------------------------------------------
# Nine-by-nine platform pictograms. Each lit cell uses the medium LED pitch.
_HEADER_MARKS = {
    "mock:overview": (0x1EF, 0x129, 0x129, 0x1EF, 0, 0x1EF, 0x129, 0x129, 0x1EF),
    "train": (0x07C, 0x0FE, 0x082, 0x082, 0x0FE, 0x0AA, 0x07C, 0x044, 0x082),
    "weather": (0x010, 0x092, 0x038, 0x044, 0x145, 0x044, 0x038, 0x092, 0x010),
    "calendar": (0x044, 0x1FF, 0x145, 0x1FF, 0x101, 0x155, 0x101, 0x155, 0x1FF),
    "custom": (0x1FF, 0x111, 0x111, 0x010, 0x010, 0x010, 0x010, 0x010, 0x07C),
}

# ---------------------------------------------------------------------------
# 渲染器主类
# ---------------------------------------------------------------------------
class BoardRenderer:
    """
    将一个 BoardContent 渲染到给定 Surface。

    可复用：每帧调用 render()，内部不持有任何状态（状态由 animations.py 管理）。
    ticker 滚动偏移量由外部（animations.py）传入。
    """

    def __init__(self, colors: dict):
        self.colors = colors
        primary = colors["amber"]
        self._line = tuple(12 + channel // 5 for channel in primary)
        self._band = tuple(9 + channel // 10 for channel in primary)
        self._focus = tuple(10 + channel // 6 for channel in primary)
        self._substrate_cache: dict = {}  # {(w,h): pygame.Surface}

    # ------------------------------------------------------------------
    # 暗点阵底板（模拟未点亮 LED 矩阵）
    # ------------------------------------------------------------------

    def _get_substrate(self, w: int, h: int) -> pygame.Surface:
        key = (w, h)
        if key not in self._substrate_cache:
            surf = pygame.Surface((w, h))
            surf.fill((8, 8, 8))
            dot_color = (19, 18, 16)
            for cy in range(1, h, 3):
                for cx in range(1, w, 3):
                    surf.set_at((cx, cy), dot_color)
            self._substrate_cache[key] = surf
        return self._substrate_cache[key]

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    def render(self, surface: pygame.Surface, content: BoardContent,
               ticker_offset: int = 0,
               rows_scroll_offset: int = 0,
               ticker_page: Optional[int] = None) -> None:
        w, h = surface.get_size()
        if content.provider_id == "custom" and not any((
                content.title, content.subtitle, content.rows, content.header_left,
                content.header_right, content.footer, content.status_text, content.ticker)):
            content = replace(content, title="CUSTOM", subtitle="NO CONTENT",
                              footer="MANUAL TEXT")

        # 暗点阵底板替代纯黑填充
        surface.blit(self._get_substrate(w, h), (0, 0))

        # 区域划分
        header_h, title_h, footer_h = self._region_heights(w, h, content)

        rows_h   = h - header_h - title_h - footer_h

        y_header = 0
        y_title  = header_h
        y_rows   = header_h + title_h
        y_footer = h - footer_h

        # 渲染各区域
        self._draw_header(surface, content, 0, y_header, w, header_h)
        self._draw_title(surface, content, 0, y_title, w, title_h)
        self._draw_rows(surface, content, 0, y_rows, w, rows_h, rows_scroll_offset)
        if footer_h > 0:
            self._draw_footer(surface, content, 0, y_footer, w, footer_h,
                              ticker_offset, ticker_page)

        # 顶层分隔线
        self._draw_separator(surface, y_title, w)
        self._draw_separator(surface, y_rows, w)
        if footer_h > 0:
            self._draw_separator(surface, y_footer, w)

    def get_rows_area_height(self, surface_h: int, has_ticker: bool = False,
                             content: "BoardContent | None" = None,
                             surface_w: int = 0,
                             ticker_page: Optional[int] = None) -> int:
        """返回内容行区域高度（供 animations.py 计算翻页）。"""
        header_h, title_h, footer_h = self._region_heights(
            surface_w or 600, surface_h, content or BoardContent())
        _ = has_ticker, surface_w, ticker_page
        return surface_h - header_h - title_h - footer_h

    def get_row_height(self, surface_h: int, content: BoardContent,
                       surface_w: int = 0) -> int:
        area_h = self.get_rows_area_height(surface_h, content=content,
                                           surface_w=surface_w)
        char_h = max([measure_text("A", FontSize.SMALL)[1]] + [
            measure_text(row.left + row.right, FontSize.SMALL)[1]
            for row in content.rows])
        # Allow more leading on sectioned timetables and short lists.
        roomy = len(content.rows) < 10 or any(row.section for row in content.rows)
        cap = (74 if roomy else 50) if surface_h >= 800 else 38
        return min(cap, max(char_h + 8,
                            area_h // max(len(content.rows), 1)))

    # ------------------------------------------------------------------
    # 模板解析与 Info footer 高度计算
    # ------------------------------------------------------------------

    def _resolve_template(self, content: "BoardContent") -> str:
        """解析实际使用的模板类型。"""
        if content.template == "train":
            return "train"
        if content.template == "info":
            return "info"
        # auto fallback: 有 carriage_hint 走 train，否则走 info
        return "train" if content.carriage_hint else "info"

    def _info_footer_height(self, content: "BoardContent") -> int:
        """Info Template 的 footer 高度：按实际需要的行数计算。"""
        _, SMALL_H = measure_text("A", FontSize.SMALL)
        row_h = SMALL_H + 12
        n = 0
        if content.ticker:      n += 1
        if content.footer:      n += 1
        if content.status_text: n += 1
        return n * row_h  # 可为 0

    # ------------------------------------------------------------------
    # 私有：各区域绘制
    # ------------------------------------------------------------------

    def _draw_header(self, surface, content, x, y, w, h):
        c = self.colors
        pad = 12

        header_left = self._resolve_header_text(
            content.header_left, content.header_left_clock_format)
        header_right = self._resolve_header_text(
            content.header_right, content.header_right_clock_format)

        usable_w = max(0, w - 2 * pad)
        if header_right:
            right_limit = usable_w if not header_left else usable_w // 2
            header_right = fit_text(header_right, FontSize.MEDIUM, right_limit)
        right_w, _ = measure_text(header_right, FontSize.MEDIUM)
        left_limit = usable_w - right_w - (12 if header_right else 0)
        # Never sacrifice a station name or warning to make room for a pictogram.
        mark = _HEADER_MARKS.get(content.provider_id)
        if mark and header_left and measure_text(header_left, FontSize.MEDIUM)[0] + 48 <= left_limit:
            color = _resolve_color(content.header_color, c)
            top = y + (h - 36) // 2
            for i, bits in enumerate(mark):
                for j in range(9):
                    if bits & (256 >> j):
                        surface.fill(color, (x + pad + j * 4, top + i * 4, 3, 3))
            x += 48
            w -= 48
            left_limit -= 48
        header_left = fit_text(header_left, FontSize.MEDIUM, left_limit)
        char_h = measure_text(header_left + header_right, FontSize.MEDIUM)[1]
        mid_y = y + max(0, (h - char_h) // 2)

        if header_left:
            render_text(surface, header_left, x + pad, mid_y,
                        FontSize.MEDIUM, _resolve_color(content.header_color, c))
        if header_right:
            render_text_right_aligned(surface, header_right,
                                      x + w - pad, mid_y,
                                      FontSize.MEDIUM, _resolve_color("white", c))

    @staticmethod
    def _resolve_header_text(text: str, clock_format: Optional[str]) -> str:
        if not clock_format:
            return text
        return _dt.datetime.now().strftime(clock_format).upper()

    def _resolve_title_font(self, content, avail_w: int, pad: int) -> "FontSize":
        """
        解析 title 实际使用的字号（遵守字体冻结规则）。
        AUTO: 优先 XLARGE，超宽降级到 LARGE。
        title 渲染前必须 upper()，避免小写触发 5×7→7×9 fallback。
        """
        size_str = getattr(content, "title_size", "AUTO")
        raw_text = self._resolve_title_text(content)
        text = raw_text.upper() if raw_text else ""
        usable_w = avail_w - 2 * pad

        if size_str == "XLARGE":
            return FontSize.XLARGE
        if size_str == "LARGE":
            return FontSize.LARGE

        # AUTO: 优先 XLARGE；超长标题仍由 _draw_title 在 LARGE 下按像素截短。
        xl_w, _ = measure_text(text, FontSize.XLARGE)
        if xl_w <= usable_w:
            return FontSize.XLARGE
        return FontSize.LARGE

    @staticmethod
    def _resolve_title_text(content) -> str:
        clock_format = getattr(content, "title_clock_format", None)
        if clock_format:
            return _dt.datetime.now().strftime(clock_format).upper()
        return content.title or ""

    def _draw_title(self, surface, content, x, y, w, h):
        c = self.colors
        pad = 12

        title_font = self._resolve_title_font(content, w, pad)
        title_char_h = measure_text(self._resolve_title_text(content).upper(), title_font)[1]
        sub_char_h = measure_text((content.subtitle or "") + (content.page_label or ""), FontSize.SMALL)[1]

        title_raw = self._resolve_title_text(content)
        gap = 12 if h >= 110 else 8
        group_h = title_char_h if title_raw else 0
        if content.subtitle or content.page_label:
            group_h += sub_char_h + (gap if title_raw else 0)
        base_y = y + (h - group_h) // 2

        if title_raw:
            # LARGE / XLARGE 必须 uppercase
            title_text = title_raw.upper() if title_font in (FontSize.LARGE, FontSize.XLARGE) else title_raw
            title_text = fit_text(title_text, title_font, w - 2 * pad)
            render_text(surface, title_text, x + pad, base_y,
                        title_font,
                        _resolve_color(content.title_color, c))
        if content.subtitle or content.page_label:
            sub_y = base_y + title_char_h + gap if title_raw else base_y
            usable_w = max(0, w - 2 * pad)
            page_label = fit_text(content.page_label, FontSize.SMALL,
                                  usable_w // 2 if content.subtitle else usable_w)
            page_w, _ = measure_text(page_label, FontSize.SMALL)
            subtitle_w = usable_w - page_w - (12 if page_label else 0)
            subtitle = fit_text(content.subtitle, FontSize.SMALL, subtitle_w)
            if subtitle:
                render_text(surface, subtitle, x + pad, sub_y,
                            FontSize.SMALL,
                            _resolve_color(content.subtitle_color, c))
            if page_label:
                render_text_right_aligned(surface, page_label,
                                          x + w - pad, sub_y,
                                          FontSize.SMALL,
                                          _resolve_color(content.subtitle_color, c))

    def _draw_rows(self, surface, content, x, y, w, h, scroll_offset):
        if not content.rows:
            return
        c = self.colors
        pad = 12

        row_h = self.get_row_height(surface.get_height(), content, w)
        visible_h = (h // row_h) * row_h if len(content.rows) * row_h > h else h
        clip_rect = pygame.Rect(x, y, w, visible_h)
        old_clip = surface.get_clip()
        surface.set_clip(clip_rect)

        for i, row in enumerate(content.rows):
            ry = y + i * row_h - scroll_offset
            if ry + row_h < y or ry > y + h:
                continue
            if row.highlight or row.section:
                surface.fill(self._focus if row.highlight else self._band,
                             (x, ry, w, row_h))
            elif i and not content.rows[i - 1].section:
                pygame.draw.line(surface, self._band, (x + pad, ry), (x + w - pad, ry))

            char_h = measure_text(row.left + row.right, FontSize.SMALL)[1]
            text_y = ry + (row_h - char_h) // 2
            indent = max(0, min(row.indent, w // 4))

            usable_w = max(0, w - 2 * pad - indent)
            right = fit_text(row.right, FontSize.SMALL,
                             usable_w // 2 if row.left else usable_w)
            right_w, _ = measure_text(right, FontSize.SMALL)
            left = fit_text(row.left, FontSize.SMALL,
                            usable_w - right_w - (12 if right else 0))

            if left:
                render_text(surface, left, x + pad + indent, text_y,
                            FontSize.SMALL,
                            _resolve_color("white" if row.section else row.left_color, c))
            if right:
                render_text_right_aligned(surface, right,
                                          x + w - pad, text_y,
                                          FontSize.SMALL,
                                          _resolve_color("white" if row.section else row.right_color, c))

        surface.set_clip(old_clip)

    # ------------------------------------------------------------------
    # 底部区段：按模板分发
    # ------------------------------------------------------------------

    def _draw_footer(self, surface, content, x, y, w, h,
                     ticker_offset=0, ticker_page=None):
        tpl = self._resolve_template(content)
        if tpl == "train":
            self._draw_footer_train(surface, content, x, y, w, h,
                                    ticker_offset, ticker_page)
        else:
            self._draw_footer_info(surface, content, x, y, w, h,
                                   ticker_offset, ticker_page)

    # ------------------------------------------------------------------
    # Train Template footer：carriage → operator → ticker → status
    # ------------------------------------------------------------------

    def _draw_footer_train(self, surface, content, x, y, w, h,
                           ticker_offset=0, ticker_page=None):
        c = self.colors
        pad = 12
        _, SMALL_H = measure_text("A", FontSize.SMALL)

        # 四子区自适应分配（参考图：carriage ≈40%，operator ≈30%，status ≈30%）
        row_h = SMALL_H + 12
        status_sub = row_h if content.status_text else 0
        ticker_sub = row_h if content.ticker else 0
        operator_sub = row_h if content.footer else 0
        carriage_sub = 44 if content.carriage_hint else 0

        y_carriage = y
        y_operator = y + carriage_sub
        y_ticker   = y + carriage_sub + operator_sub
        y_status   = y + h - status_sub

        # 子区背景
        pygame.draw.rect(surface, (12, 8, 0), (x, y_operator, w, operator_sub))
        pygame.draw.rect(surface, (12, 12, 10), (x, y_status, w, status_sub))

        # 内部分隔线
        self._draw_separator(surface, y_operator, w)
        if content.ticker:
            self._draw_separator(surface, y_ticker, w)
        self._draw_separator(surface, y_status, w)

        # ---- carriage 车厢图 ----
        if content.carriage_hint and carriage_sub > 0:
            self._draw_carriage(surface, content.carriage_hint,
                                x, y_carriage, w, carriage_sub)

        # ---- operator 名称 ----
        char_h = SMALL_H
        op_mid_y = y_operator + (operator_sub - char_h) // 2
        if content.footer:
            render_text(surface, fit_text(content.footer.upper(), FontSize.SMALL, w - 2 * pad),
                        x + pad, op_mid_y,
                        FontSize.SMALL,
                        _resolve_color(content.footer_color, c))

        # ---- ticker 跑马灯（倒数第二层） ----
        if content.ticker and ticker_sub > 0:
            self._draw_ticker(surface, content.ticker,
                              x, y_ticker, w, ticker_sub, ticker_offset,
                              ticker_page)

        # ---- status 绿色状态（最底层）----
        st_mid_y = y_status + (status_sub - char_h) // 2
        if content.status_text:
            render_text(surface, fit_text(content.status_text, FontSize.SMALL, w - 2 * pad),
                        x + pad, st_mid_y,
                        FontSize.SMALL,
                        _resolve_color(content.status_color, c))

    # ------------------------------------------------------------------
    # Info Template footer：ticker → footer/source → status（紧凑，content-driven）
    # status 永远在最底部（结论行）
    # ------------------------------------------------------------------

    def _draw_footer_info(self, surface, content, x, y, w, _h,
                          ticker_offset=0, ticker_page=None):
        c = self.colors
        pad = 12
        _, SMALL_H = measure_text("A", FontSize.SMALL)
        row_h = SMALL_H + 12

        # 从上到下：ticker → footer → status（status 固定最底部）
        # 先确定每行的 y 坐标
        cur_y = y

        if content.ticker:
            self._draw_ticker(surface, content.ticker,
                              x, cur_y, w, row_h, ticker_offset,
                              ticker_page)
            cur_y += row_h
            self._draw_separator(surface, cur_y, w)

        if content.footer:
            pygame.draw.rect(surface, (12, 8, 0), (x, cur_y, w, row_h))
            mid_y = cur_y + (row_h - SMALL_H) // 2
            render_text(surface, fit_text(content.footer.upper(), FontSize.SMALL, w - 2 * pad),
                        x + pad, mid_y,
                        FontSize.SMALL,
                        _resolve_color(content.footer_color, c))
            cur_y += row_h
            self._draw_separator(surface, cur_y, w)

        if content.status_text:
            pygame.draw.rect(surface, (12, 12, 10), (x, cur_y, w, row_h))
            mid_y = cur_y + (row_h - SMALL_H) // 2
            render_text(surface, fit_text(content.status_text, FontSize.SMALL, w - 2 * pad),
                        x + pad, mid_y,
                        FontSize.SMALL,
                        _resolve_color(content.status_color, c))

    def _draw_carriage(self, surface, carriage_hint, x, y, w, h):
        """渲染车厢方块图。本轮仅支持 count 格式 "N"。"""
        try:
            n_coaches = int(carriage_hint.split(":")[0])
        except (ValueError, IndexError):
            return
        if n_coaches <= 0:
            return

        pad = 8
        box_h = max(8, min(int(h * 0.55), 22))
        box_gap = 1   # 参考图中车厢矩形几乎紧贴，1px 缝隙
        avail_w = w - 2 * pad
        box_w = min(24, (avail_w - box_gap * (n_coaches - 1)) // n_coaches)
        if box_w <= 0:
            return

        total_w = n_coaches * box_w + (n_coaches - 1) * box_gap
        start_x = x + (w - total_w) // 2
        box_y   = y + (h - box_h) // 2

        amber = self.colors.get("amber", (255, 149, 0))
        for i in range(n_coaches):
            bx = start_x + i * (box_w + box_gap)
            pygame.draw.rect(surface, amber, (bx, box_y, box_w, box_h), 1)

    def _draw_ticker(self, surface, text, x, y, w, h, offset,
                     ticker_page=None):
        c = self.colors
        _, char_h = measure_text(text, FontSize.SMALL)

        clip_rect = pygame.Rect(x, y, w, h)
        old_clip = surface.get_clip()
        surface.set_clip(clip_rect)

        if ticker_page is not None:
            pages = self.ticker_pages(text, w)
            page = pages[ticker_page % len(pages)]
            mid_y = y + (h - char_h) // 2
            render_text(surface, page, x + 8, mid_y,
                        FontSize.SMALL, _resolve_color("amber", c))
        else:
            mid_y = y + (h - char_h) // 2
            text_w, _ = measure_text(text, FontSize.SMALL)
            gap = 60
            tx = x - (offset % (text_w + gap))
            while tx < x + w:
                render_text(surface, text, tx, mid_y,
                            FontSize.SMALL, _resolve_color("amber", c))
                tx += text_w + gap

        surface.set_clip(old_clip)

    def ticker_page_count(self, text: str, w: int) -> int:
        return len(self.ticker_pages(text, w))

    def ticker_pages(self, text: str, w: int) -> list:
        """低功耗 ticker：保持单行，按可用宽度拆成分页片段。"""
        usable_w = max(1, w - 24)
        words = normalize_text(text).split()
        if not words:
            return [""]

        pages = []
        current = ""
        for word in words:
            while measure_text(word, FontSize.SMALL)[0] > usable_w:
                if current:
                    pages.append(current)
                    current = ""
                split_at = 1
                while (split_at < len(word) and
                       measure_text(word[:split_at + 1], FontSize.SMALL)[0] <= usable_w):
                    split_at += 1
                pages.append(word[:split_at])
                word = word[split_at:]
            if not word:
                continue

            candidate = word if not current else f"{current} {word}"
            if measure_text(candidate, FontSize.SMALL)[0] <= usable_w:
                current = candidate
                continue
            if current:
                pages.append(current)
                current = word

        if current:
            pages.append(current)

        return pages or [""]

    def _draw_separator(self, surface, y, w):
        pygame.draw.line(surface, self._line, (0, y), (w, y), 1)

    def _region_heights(self, w, h, content):
        header_text = (self._resolve_header_text(content.header_left, content.header_left_clock_format)
                       + self._resolve_header_text(content.header_right, content.header_right_clock_format))
        header_h = max(measure_text(header_text, FontSize.MEDIUM)[1] + 16,
                       min(80, int(h * 0.08)))
        title = self._resolve_title_text(content).upper()
        title_size = self._resolve_title_font(content, w, 12)
        title_h = measure_text(title, title_size)[1] + 16 if title else 0
        if content.subtitle or content.page_label:
            title_h += measure_text((content.subtitle or "") + (content.page_label or ""),
                                    FontSize.SMALL)[1] + 8
        if title_h:
            title_h = max(title_h, min(int(h * 0.17), title_h + 42))
        footer_h = self._info_footer_height(content)
        if self._resolve_template(content) == "train" and content.carriage_hint:
            footer_h += 44
        return header_h, title_h, footer_h

"""Geometry calculations for the panelled phone mirror."""

from __future__ import annotations

from dataclasses import dataclass

from .config import Config

# The decorative phone body around the actual mirrored rectangle.
FRAME_SIDE = 14
FRAME_TOP = 26
FRAME_BOTTOM = 26


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def as_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}


@dataclass(frozen=True)
class Layout:
    screen: Rect
    frame: Rect
    panel: Rect
    tab_open: Rect
    tab_closed: Rect


def compute_layout(screen: Rect, aspect: float, cfg: Config) -> Layout:
    """Compute the panel rectangle for a phone screen aspect ratio.

    ``aspect`` is width / height of the phone display.  Portrait screens give
    a narrow side panel; landscape screens get a wider one.
    """

    if not 0.2 <= aspect <= 5.0:
        aspect = 1080 / 2424

    max_frame_height = max(200, int(screen.height * cfg.panel_height_fraction))
    max_video_height = max(
        200, max_frame_height - FRAME_TOP - FRAME_BOTTOM
    )
    tab_width = max(16, min(cfg.tab_width, screen.width))
    tab_height = max(60, min(cfg.tab_height, max_video_height))

    if aspect < 1.0:
        width = min(cfg.panel_width, screen.width - 2 * FRAME_SIDE)
        height = round(width / aspect)
        if height > max_video_height:
            height = max_video_height
            width = round(height * aspect)
    else:
        # Landscape phone content needs a wider window.  Keep it a panel, not
        # a second desktop: at most 50% of the screen width and 65% height.
        max_width = int(screen.width * 0.5)
        height = min(int(screen.height * 0.65), round(max_width / aspect))
        width = round(height * aspect)

    width = max(200, min(width, screen.width - 2 * FRAME_SIDE))
    height = max(200, min(height, screen.height - FRAME_TOP - FRAME_BOTTOM))

    frame_width = width + 2 * FRAME_SIDE
    frame_height = height + FRAME_TOP + FRAME_BOTTOM
    frame_x = screen.right - frame_width
    frame_y = screen.y + (screen.height - frame_height) // 2

    panel = Rect(frame_x + FRAME_SIDE, frame_y + FRAME_TOP, width, height)
    frame = Rect(frame_x, frame_y, frame_width, frame_height)

    tab_y = frame.y + (frame.height - tab_height) // 2
    tab_open = Rect(frame.x - tab_width, tab_y, tab_width, tab_height)
    tab_closed = Rect(screen.right - tab_width, tab_y, tab_width, tab_height)

    return Layout(
        screen=screen,
        frame=frame,
        panel=panel,
        tab_open=tab_open,
        tab_closed=tab_closed,
    )

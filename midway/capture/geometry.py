"""Physical desktop rectangles, with exclusive right and bottom edges."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    @property
    def size(self):
        return self.width, self.height

    def intersection(self, other):
        x, y = max(self.x, other.x), max(self.y, other.y)
        right = min(self.x + self.width, other.x + other.width)
        bottom = min(self.y + self.height, other.y + other.height)
        return Rect(x, y, max(0, right - x), max(0, bottom - y))


@dataclass(frozen=True)
class Display:
    bounds: Rect
    scale: float


def placement(client, displays, card_size, margin=12):
    """Choose the largest usable slice. On Windows Qt keeps native screen origins."""
    best = None
    area = 0
    w, h = card_size
    for index, display in enumerate(displays):
        screen, scale = display.bounds, display.scale
        part = client.intersection(screen)
        if part.width < (w + 2*margin)*scale or part.height < (h + 2*margin)*scale:
            continue
        if part.width * part.height > area:
            area = part.width * part.height
            x = screen.x + round((part.x + part.width - screen.x) / scale) - w - margin
            y = screen.y + round((part.y - screen.y) / scale) + margin
            best = index, x, y
    return best


@dataclass(frozen=True)
class WindowState:
    client: Rect
    frame: Rect
    outer: Rect
    dpi: int
    focused: bool
    visible: bool

    def crop(self, size):
        # WGC normally omits invisible resize borders. Never guess at stale sizes.
        for bounds in (self.frame, self.outer, self.client):
            if bounds.size == size and bounds.intersection(self.client) == self.client:
                return Rect(self.client.x-bounds.x, self.client.y-bounds.y, *self.client.size)
        return None

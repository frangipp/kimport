"""Sort a list by a click on the title of a column: once from the smallest, once more from
the largest. An arrow in the title shows the order.

The page keeps its own objects (one per row) and redraws its list from them; ``ColumnSort``
only puts them in order (``sort``) and asks the page to redraw (``on_change``) after a click.
Columns are compared as text, with numbers taken as numbers ("A2" before "A10"), without
caring about capital letters; an empty cell always goes last."""

from __future__ import annotations

import re
from typing import Callable, List, Optional, Sequence, Tuple, TypeVar

import wx

T = TypeVar("T")
_NUMBER = re.compile(r"(\d+(?:\.\d+)?)")


def sort_key(text: str) -> Tuple:
    """Key that orders "R2" before "R10", and "1.5 mm" before "10 mm"."""
    parts = _NUMBER.split(text.strip().lower())
    return tuple((0, float(p), "") if i % 2 else (1, 0.0, p) for i, p in enumerate(parts) if p)


def sort_rows(items: Sequence[T], texts: Callable[[T], Sequence[str]], column: int,
              descending: bool) -> List[T]:
    """``items`` by the text of their ``column`` (``texts(item)`` gives every column). The
    sort is stable: equal rows keep their order. Empty cells stay at the end."""
    filled = [x for x in items if str(texts(x)[column]).strip()]
    empty = [x for x in items if not str(texts(x)[column]).strip()]
    filled.sort(key=lambda x: sort_key(str(texts(x)[column])), reverse=descending)
    return filled + empty


class ColumnSort:
    """Sorting of one wx.ListCtrl. ``first``: the columns before it hold no text (the
    buttons of a ButtonList) and are not sorted; the page counts its columns from there."""

    def __init__(self, listctrl: wx.ListCtrl, on_change: Callable[[], None], first: int = 0):
        self.list, self.on_change, self.first = listctrl, on_change, first
        self.column: Optional[int] = None      # page column, None: the order of the page
        self.descending = False
        self.titles = [listctrl.GetColumn(i).GetText() for i in range(listctrl.GetColumnCount())]
        listctrl.Bind(wx.EVT_LIST_COL_CLICK, self._clicked)

    def sort(self, items: Sequence[T], texts: Callable[[T], Sequence[str]]) -> List[T]:
        """``items`` in the order chosen by the user (as given when nothing was clicked)."""
        if self.column is None:
            return list(items)
        return sort_rows(items, texts, self.column, self.descending)

    def set(self, column: Optional[int], descending: bool = False) -> None:
        self.column, self.descending = column, descending
        self._show_arrow()
        self.on_change()

    def _clicked(self, evt) -> None:
        col = evt.GetColumn() - self.first
        if col < 0:                                # a column of buttons, or outside
            return
        self.set(col, descending=not self.descending if col == self.column else False)

    def _show_arrow(self) -> None:
        if self.column is None:
            return
        col = self.column + self.first
        if hasattr(self.list, "ShowSortIndicator"):            # wxWidgets 3.1.6 and later
            self.list.ShowSortIndicator(col, not self.descending)
            return
        for i, title in enumerate(self.titles):                # older: an arrow in the text
            if i >= self.first:
                item = self.list.GetColumn(i)
                arrow = (" ▼" if self.descending else " ▲") if i == col else ""
                item.SetText(title + arrow)
                self.list.SetColumn(i, item)

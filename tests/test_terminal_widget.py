"""Tests for the Qt terminal widget: painting state, keys, resize, paste, scrollback."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QFontDatabase, QFontInfo, QFontMetricsF, QGuiApplication, QWheelEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget
from pytestqt.qtbot import QtBot

from ohmyssh.core.terminal import SCROLLBACK_LINES
from ohmyssh.ui.terminalWidget import AUTO_SCROLL_INTERVAL_MS, TerminalWidget
from ohmyssh.ui.theme import PREFERRED_MONOSPACE, monospaceFamily


def _collect(widget: TerminalWidget) -> list[bytes]:
    received: list[bytes] = []
    widget.inputBytes.connect(received.append)
    return received


def test_feed_updates_session(qtbot: QtBot) -> None:
    widget = TerminalWidget()
    qtbot.addWidget(widget)
    widget.feed(b"hello")
    assert widget.session.lines()[0].startswith("hello")


def test_terminal_uses_an_installed_monospace_font_without_substitution(qtbot: QtBot) -> None:
    """Naming a font the platform lacks makes Qt substitute one and warn on every launch."""
    widget = TerminalWidget()
    qtbot.addWidget(widget)
    font = widget.terminalFont()
    resolved = QFontInfo(font)
    assert resolved.fixedPitch()
    assert font.family() == monospaceFamily()
    installed = [family for family in PREFERRED_MONOSPACE.get(sys.platform, []) if family in QFontDatabase.families()]
    if installed:
        assert font.family() == installed[0] == resolved.family()


def test_text_runs_land_exactly_on_the_cell_grid(qtbot: QtBot) -> None:
    """A run of text must end where the grid says its last cell does, or the cursor floats away from it.

    Fonts have fractional advances, so an integer cell width drifts from the
    drawn text by a pixel per character unless the font is padded to the cell.
    """
    for size in (10, 11, 12, 13):
        widget = TerminalWidget(fontSize=size)
        qtbot.addWidget(widget)
        cellWidth, _ = widget.cellSize()
        prompt = "[cetlocron@cetlodevweb02 ~]$ "
        drawn = QFontMetricsF(widget.terminalFont()).horizontalAdvance(prompt)
        assert abs(drawn - len(prompt) * cellWidth) < 0.01, f"{size}pt: drawn {drawn} vs grid {len(prompt) * cellWidth}"


def test_resize_follows_cell_grid(qtbot: QtBot) -> None:
    widget = TerminalWidget()
    qtbot.addWidget(widget)
    widget.show()
    cellWidth, cellHeight = widget.cellSize()
    with qtbot.waitSignal(widget.sizeChanged) as blocker:
        widget.resize(cellWidth * 100 + 3, cellHeight * 30 + 2)
    assert blocker.args == [100, 30]
    assert widget.gridSize() == (100, 30)
    assert widget.session.size() == (100, 30)


def test_printable_keys_emit_bytes(qtbot: QtBot) -> None:
    widget = TerminalWidget()
    qtbot.addWidget(widget)
    received = _collect(widget)
    qtbot.keyClick(widget, "a")
    qtbot.keyClick(widget, Qt.Key.Key_Return)
    assert received == [b"a", b"\r"]


def test_control_and_navigation_keys(qtbot: QtBot) -> None:
    widget = TerminalWidget()
    qtbot.addWidget(widget)
    received = _collect(widget)
    qtbot.keyClick(widget, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClick(widget, Qt.Key.Key_Up)
    qtbot.keyClick(widget, Qt.Key.Key_BracketLeft, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClick(widget, Qt.Key.Key_Shift)
    assert received == [b"\x03", b"\x1b[A", b"\x1b"]


def test_tab_and_shift_tab_go_to_the_shell_not_to_focus_traversal(qtbot: QtBot) -> None:
    window = QWidget()
    layout = QVBoxLayout(window)
    other = QLineEdit()
    widget = TerminalWidget()
    layout.addWidget(other)
    layout.addWidget(widget)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    widget.setFocus()
    qtbot.waitUntil(widget.hasFocus)
    received = _collect(widget)
    qtbot.keyClick(widget, Qt.Key.Key_Tab)
    qtbot.keyClick(widget, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
    assert received == [b"\t", b"\x1b[Z"]
    assert widget.hasFocus()
    assert not other.hasFocus()


def test_paste_sends_clipboard_with_cr_line_endings(qtbot: QtBot) -> None:
    widget = TerminalWidget()
    qtbot.addWidget(widget)
    received = _collect(widget)
    QGuiApplication.clipboard().setText("one\r\ntwo\nthree")
    qtbot.keyClick(
        widget,
        Qt.Key.Key_V,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    assert received == [b"one\rtwo\rthree"]


def _wheel(widget: TerminalWidget, steps: int) -> None:
    event = QWheelEvent(
        QPointF(5, 5),
        QPointF(5, 5),
        QPoint(0, 0),
        QPoint(0, steps * 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


def test_wheel_scrolls_into_history_and_output_returns_to_bottom(qtbot: QtBot) -> None:
    widget = TerminalWidget()
    qtbot.addWidget(widget)
    widget.show()
    cellWidth, cellHeight = widget.cellSize()
    widget.resize(cellWidth * 40, cellHeight * 5)
    widget.feed(b"\r\n".join(f"line{i}".encode() for i in range(20)))
    assert widget.scrollOffset() == 0

    _wheel(widget, 1)
    assert widget.scrollOffset() == 3
    assert widget.visibleLines()[0].startswith("line12")

    _wheel(widget, 10)
    assert widget.scrollOffset() == 15
    assert widget.visibleLines()[0].startswith("line0")

    widget.feed(b"\r\nmore")
    assert widget.scrollOffset() == 0
    assert widget.visibleLines()[-1].startswith("more")


def test_visible_lines_match_session_when_not_scrolled(qtbot: QtBot) -> None:
    widget = TerminalWidget()
    qtbot.addWidget(widget)
    widget.feed(b"abc")
    assert widget.visibleLines() == widget.session.lines()


def _shownTerminal(qtbot: QtBot, cols: int = 40, rows: int = 5) -> TerminalWidget:
    widget = TerminalWidget()
    qtbot.addWidget(widget)
    with qtbot.waitExposed(widget):
        widget.show()
    cellWidth, cellHeight = widget.cellSize()
    widget.resize(cellWidth * cols, cellHeight * rows)
    return widget


def _cellCenter(widget: TerminalWidget, row: int, col: int) -> QPoint:
    cellWidth, cellHeight = widget.cellSize()
    return QPoint(col * cellWidth + cellWidth // 2, row * cellHeight + cellHeight // 2)


def _drag(widget: TerminalWidget, qtbot: QtBot, start: tuple[int, int], end: tuple[int, int]) -> None:
    qtbot.mousePress(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, *start))
    qtbot.mouseMove(widget, pos=_cellCenter(widget, *end))
    qtbot.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, *end))


def test_drag_selects_cells_and_copy_shortcuts_copy_them(qtbot: QtBot) -> None:
    widget = _shownTerminal(qtbot)
    widget.feed(b"hello world\r\nsecond line")
    assert widget.selectedText() == ""
    _drag(widget, qtbot, (0, 6), (1, 5))
    assert widget.selectedText() == "world\nsecond"

    clipboard = QGuiApplication.clipboard()
    clipboard.setText("")
    qtbot.keyClick(widget, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert clipboard.text() == "world\nsecond"
    clipboard.setText("")
    qtbot.keyClick(widget, Qt.Key.Key_Insert, Qt.KeyboardModifier.ControlModifier)
    assert clipboard.text() == "world\nsecond"

    # Ctrl+C is still the interrupt and never touches the clipboard.
    received = _collect(widget)
    clipboard.setText("untouched")
    qtbot.keyClick(widget, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert received == [b"\x03"]
    assert clipboard.text() == "untouched"

    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, 0, 0))
    assert widget.selectedText() == ""


def test_backward_drag_and_copy_without_a_selection(qtbot: QtBot) -> None:
    widget = _shownTerminal(qtbot)
    widget.feed(b"hello world")
    _drag(widget, qtbot, (0, 10), (0, 6))
    assert widget.selectedText() == "world"
    assert widget.copySelection()
    widget.clearSelection()
    assert widget.selectedText() == ""
    assert not widget.copySelection()
    received = _collect(widget)
    QGuiApplication.clipboard().setText("kept")
    qtbot.keyClick(widget, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert received == []
    assert QGuiApplication.clipboard().text() == "kept"


def test_double_click_selects_a_word_and_triple_click_a_line(qtbot: QtBot) -> None:
    widget = _shownTerminal(qtbot)
    widget.feed(b"ls -la /home/jeb")
    qtbot.mouseDClick(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, 0, 9))
    assert widget.selectedText() == "/home/jeb"
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, 0, 9))
    assert widget.selectedText() == "ls -la /home/jeb"


def test_selection_stays_on_its_lines_while_scrolling_and_during_output(qtbot: QtBot) -> None:
    widget = _shownTerminal(qtbot)
    widget.feed(b"\r\n".join(f"line{i}".encode() for i in range(20)))
    assert widget.visibleLines()[2].startswith("line17")
    _drag(widget, qtbot, (2, 0), (2, 5))
    assert widget.selectedText() == "line17"

    _wheel(widget, 1)
    assert widget.visibleLines()[0].startswith("line12")
    assert widget.selectedText() == "line17"

    widget.feed(b"\r\nline20")
    assert widget.scrollOffset() == 0
    assert widget.selectedText() == "line17"


def test_selecting_in_a_scrolled_back_view_reads_history(qtbot: QtBot) -> None:
    widget = _shownTerminal(qtbot)
    widget.feed(b"\r\n".join(f"line{i}".encode() for i in range(20)))
    _wheel(widget, 10)
    assert widget.visibleLines()[0].startswith("line0")
    _drag(widget, qtbot, (1, 0), (3, 5))
    assert widget.selectedText() == "line1\nline2\nline3"
    assert widget.cellAtPoint(_cellCenter(widget, 1, 3)) == (1, 3)


def test_turning_the_wheel_during_a_drag_extends_the_selection_past_one_screen(qtbot: QtBot) -> None:
    widget = _shownTerminal(qtbot)
    widget.feed(b"\r\n".join(f"line{i}".encode() for i in range(20)))
    qtbot.mousePress(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, 4, 5))
    _wheel(widget, 2)
    assert widget.visibleLines()[0].startswith("line9")
    qtbot.mouseMove(widget, pos=_cellCenter(widget, 0, 0))
    qtbot.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, 0, 0))
    assert widget.selectedText().split("\n") == [f"line{i}" for i in range(9, 20)]


def test_dragging_above_the_top_edge_scrolls_back_and_extends_the_selection(qtbot: QtBot) -> None:
    widget = _shownTerminal(qtbot)
    widget.feed(b"\r\n".join(f"line{i}".encode() for i in range(20)))
    aboveTop = QPoint(0, -1)
    qtbot.mousePress(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, 2, 5))
    qtbot.mouseMove(widget, pos=aboveTop)
    qtbot.waitUntil(lambda: widget.scrollOffset() == 15)
    qtbot.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=aboveTop)
    assert widget.visibleLines()[0].startswith("line0")
    assert widget.selectedText().split("\n") == [f"line{i}" for i in range(18)]


def test_dragging_below_the_bottom_edge_scrolls_forward_and_extends_the_selection(qtbot: QtBot) -> None:
    widget = _shownTerminal(qtbot)
    widget.feed(b"\r\n".join(f"line{i}".encode() for i in range(20)))
    _wheel(widget, 10)
    assert widget.scrollOffset() == 15
    belowBottom = QPoint(_cellCenter(widget, 0, 5).x(), widget.height())
    qtbot.mousePress(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, 0, 0))
    qtbot.mouseMove(widget, pos=belowBottom)
    qtbot.waitUntil(lambda: widget.scrollOffset() == 0)
    qtbot.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=belowBottom)
    assert widget.selectedText().split("\n") == [f"line{i}" for i in range(20)]


def test_auto_scroll_stops_when_the_pointer_comes_back_inside_and_when_the_button_is_released(qtbot: QtBot) -> None:
    widget = _shownTerminal(qtbot)
    widget.feed(b"\r\n".join(f"line{i}".encode() for i in range(400)))
    aboveTop = QPoint(0, -1)
    qtbot.mousePress(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, 2, 5))
    qtbot.mouseMove(widget, pos=aboveTop)
    qtbot.waitUntil(lambda: widget.scrollOffset() > 0)

    qtbot.mouseMove(widget, pos=_cellCenter(widget, 1, 0))
    offsetInside = widget.scrollOffset()
    qtbot.wait(AUTO_SCROLL_INTERVAL_MS * 4)
    assert widget.scrollOffset() == offsetInside

    qtbot.mouseMove(widget, pos=aboveTop)
    qtbot.waitUntil(lambda: widget.scrollOffset() > offsetInside)
    qtbot.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=aboveTop)
    offsetReleased = widget.scrollOffset()
    qtbot.wait(AUTO_SCROLL_INTERVAL_MS * 4)
    assert widget.scrollOffset() == offsetReleased
    assert offsetReleased < 385, "the scrollback ran out, so nothing was left for a stray tick to scroll"


def test_output_during_a_drag_leaves_the_view_on_the_same_lines(qtbot: QtBot) -> None:
    """Output that yanked the view to the bottom mid-drag would pull the text out from under the pointer."""
    widget = _shownTerminal(qtbot)
    widget.feed(b"\r\n".join(f"line{i}".encode() for i in range(20)))
    _wheel(widget, 2)
    qtbot.mousePress(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, 0, 0))
    qtbot.mouseMove(widget, pos=_cellCenter(widget, 2, 5))
    shown = widget.visibleLines()
    assert shown[0].startswith("line9")

    widget.feed(b"\r\nline20\r\nline21")
    assert widget.visibleLines() == shown
    assert widget.scrollOffset() == 8

    qtbot.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=_cellCenter(widget, 2, 5))
    assert widget.selectedText() == "line9\nline10\nline11"
    widget.feed(b"\r\nline22")
    assert widget.scrollOffset() == 0


def test_buffer_lines_can_return_a_range_that_spans_history_and_screen(qtbot: QtBot) -> None:
    widget = _shownTerminal(qtbot)
    widget.feed(b"\r\n".join(f"line{i}".encode() for i in range(20)))
    assert len(widget.bufferLines()) == 20
    assert [line.rstrip() for line in widget.bufferLines(13, 17)] == ["line13", "line14", "line15", "line16"]
    assert [line.rstrip() for line in widget.bufferLines(18, 99)] == ["line18", "line19"]
    assert widget.bufferLines(20, 25) == []


def _fillScrollback(widget: TerminalWidget, historyLines: int) -> None:
    """Feed enough output to leave ``historyLines`` rows above the screen."""
    rows = widget.session.size()[1]
    widget.feed(b"\r\n".join(f"line{i} ".encode() + b"x" * 60 for i in range(historyLines + rows)))
    assert widget.session.scrollbackLength() == historyLines


def _fastest(action: Callable[[], object], repeats: int = 5) -> float:
    """The shortest of several timings, which leaves out pauses caused by other work on the machine."""
    timings: list[float] = []
    for _ in range(repeats):
        started = time.perf_counter()
        action()
        timings.append(time.perf_counter() - started)
    return min(timings)


def test_repaint_with_a_selection_costs_about_the_same_as_without(qtbot: QtBot) -> None:
    """Dragging a selection repaints on every mouse move, so a slow repaint makes selecting crawl."""
    widget = _shownTerminal(qtbot, cols=120, rows=40)
    _fillScrollback(widget, SCROLLBACK_LINES)
    for wheelSteps in (0, 100):
        _wheel(widget, wheelSteps)
        widget.clearSelection()
        plain = _fastest(widget.grab)
        _drag(widget, qtbot, (2, 0), (30, 20))
        assert widget.selectedText() != ""
        selected = _fastest(widget.grab)
        assert selected < plain * 3, f"scrolled {wheelSteps} steps: {selected * 1000:.1f} ms vs {plain * 1000:.1f} ms"


def test_scrolling_and_output_cost_does_not_grow_with_the_scrollback(qtbot: QtBot) -> None:
    """A full scrollback must scroll, repaint, and take output as fast as a nearly empty one."""

    def timings(historyLines: int) -> dict[str, float]:
        widget = _shownTerminal(qtbot, cols=120, rows=40)
        _fillScrollback(widget, historyLines)
        _wheel(widget, 10)
        scrolledRepaint = _fastest(widget.grab)
        wheel = _fastest(lambda: [_wheel(widget, step) for step in (1, -1) * 10])
        output = _fastest(lambda: [widget.feed(b"y") for _ in range(20)])
        return {"scrolled repaint": scrolledRepaint, "wheel": wheel, "output": output}

    short = timings(100)
    full = timings(SCROLLBACK_LINES)
    for name in short:
        assert full[name] < short[name] * 5, f"{name}: {full[name] * 1000:.2f} ms vs {short[name] * 1000:.2f} ms"

"""Render delimited LaTeX fragments into Telegram-ready PNGs."""

import io
import logging
import re

_MATH = re.compile(
    r"(?<!\\)(\$\$.*?\$\$|\\\[.*?\\\]|\\\(.*?\\\)|(?<!\$)\$(?!\$)(?:\\.|[^$])*?(?<!\\)\$(?!\$))",
    re.DOTALL,
)
logger = logging.getLogger("Ada.LaTeX")


def _label(index: int) -> str:
    """Spreadsheet-style labels: A..Z, AA..AZ, BA..."""
    result = ""
    number = index + 1
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _expression(fragment: str) -> str:
    if fragment.startswith("$$") and fragment.endswith("$$"):
        return fragment[2:-2].strip()
    if fragment.startswith(r"\[") and fragment.endswith(r"\]"):
        return fragment[2:-2].strip()
    if fragment.startswith(r"\(") and fragment.endswith(r"\)"):
        return fragment[2:-2].strip()
    return fragment[1:-1].strip()


def _render(expression: str, label: str) -> bytes:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    if not expression or len(expression) > 1200:
        raise ValueError("LaTeX fragment is empty or too long")
    width = max(4.5, min(18.0, len(expression) * 0.16))
    figure = Figure(figsize=(width, 1.65), dpi=180, facecolor="white")
    FigureCanvasAgg(figure)
    figure.text(0.025, 0.94, label, fontsize=14, fontweight="bold", va="top", color="#222222")
    figure.text(0.5, 0.43, f"${expression}$", fontsize=25, ha="center", va="center", color="#111111")
    output = io.BytesIO()
    figure.savefig(output, format="png", dpi=180, facecolor="white")
    figure.clear()
    return output.getvalue()


def render_math_reply(text: str, start_index: int = 0) -> tuple[str, list[tuple[str, bytes]], int]:
    """Replace each renderable math span with its label and return labeled PNGs."""
    images: list[tuple[str, bytes]] = []
    next_index = start_index

    def replace(match: re.Match) -> str:
        nonlocal next_index
        expression = _expression(match.group(0))
        label = _label(next_index)
        try:
            image = _render(expression, label)
        except Exception as exc:
            logger.debug("Не удалось отрендерить LaTeX %s: %s", label, type(exc).__name__)
            return match.group(0)
        images.append((label, image))
        next_index += 1
        return label

    return _MATH.sub(replace, text), images, next_index

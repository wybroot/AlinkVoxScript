"""Render plain transcript data only. No user markup or remote resources."""

import io
import re
from datetime import datetime
from typing import Literal

from jinja2 import Environment
from pydantic import BaseModel, ConfigDict

MIME = {
    "md": "text/markdown; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    include_timestamps: bool = True
    include_speakers: bool = True


class Export(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["md", "txt", "docx", "pdf"]
    options: Options = Options()


def filename(title: str, date: datetime, fmt: str) -> str:
    stem = re.sub(r"[^a-zA-Z0-9\u3400-\u9fff_-]", "", title)[:72] or "transcript"
    return f"{stem}_{date:%Y%m%d}.{fmt}"


def clock(ms: int) -> str:
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}"


def clean(text: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text)


def render(
    config: Export,
    title: str,
    duration: int,
    language: str,
    rows: list[tuple[int, str, str]],
) -> bytes:
    title = clean(title)
    meta = {"时长": clock(duration), "语言": language}
    if config.options.include_speakers:
        names = dict.fromkeys(clean(name) for _, name, _ in rows if name)
        if names:
            meta["说话人"] = "、".join(names)
    lines = []
    for start, name, text in rows:
        stamp = f"[{clock(start)}] " if config.options.include_timestamps else ""
        speaker = f"{clean(name)}：" if config.options.include_speakers and name else ""
        lines.append(stamp + speaker + clean(text))
    if config.format == "txt":
        return "\n".join([title, "", *lines]).encode()
    if config.format == "md":

        def escape(value: str) -> str:
            return re.sub(r"([\\<>!*_#|])", r"\\\1", value).replace("](", r"]\(")

        return (
            "\n\n".join(["# " + escape(title), *(escape(line) for line in lines)])
            + "\n"
        ).encode()
    if config.format == "docx":
        from docx import Document

        document = Document()
        document.add_heading(title, 0)
        table = document.add_table(rows=0, cols=2)
        table.style = "Table Grid"
        for key, value in meta.items():
            left, right = table.add_row().cells
            left.text = key
            right.text = value
        for line in lines:
            document.add_paragraph(line)
        output = io.BytesIO()
        document.save(output)
        return output.getvalue()
    from weasyprint import HTML

    template = Environment(autoescape=True).from_string("""
        <!doctype html><html lang="zh"><meta charset="utf-8"><style>
        @page {size:A4; margin:22mm; @bottom-center {content:counter(page)}}
        body {font:11pt/1.65 "Noto Sans CJK SC",sans-serif; overflow-wrap:anywhere}
        h1 {font-size:19pt; color:#173d40}
        table {border-collapse:collapse;width:100%}
        td {border:1px solid #c9d6db;padding:6px 10px}
        p {white-space:pre-wrap}
        </style><title>{{ title }}</title><h1>{{ title }}</h1>
        <table>{% for key,value in meta.items() %}
        <tr><td>{{ key }}</td><td>{{ value }}</td></tr>{% endfor %}</table>
        {% for line in lines %}<p>{{ line }}</p>{% endfor %}</html>""")
    return bytes(
        HTML(string=template.render(title=title, meta=meta, lines=lines)).write_pdf()
    )

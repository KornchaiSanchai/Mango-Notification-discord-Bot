"""Text sanitising, Thai/Bangkok datetime formatting and Discord embed builders."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any, Iterable

import discord

BANGKOK_TZ = timezone(timedelta(hours=7), name="Asia/Bangkok")
MAX_PREVIEW_LENGTH = 350
FOOTER_TEXT = "CMU Mango Canvas"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

# ---------------------------------------------------------------------------
# HTML → text
# ---------------------------------------------------------------------------


class _HTMLToText(HTMLParser):
    BLOCK_TAGS = {
        "p", "div", "li", "tr", "ul", "ol", "table", "blockquote", "pre", "hr",
        "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
    }
    SKIP_TAGS = {"script", "style", "head", "title", "noscript"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n• ")
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in self.BLOCK_TAGS and tag != "li":  # <li> start already adds "\n• "
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)


def html_to_text(html: str | None) -> str:
    """Convert Canvas HTML to readable plain text (tags removed, entities decoded)."""
    if not html:
        return ""
    parser = _HTMLToText()
    parser.feed(str(html))
    parser.close()
    text = "".join(parser.parts).replace("\xa0", " ").replace("\u200b", "")

    lines: list[str] = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t\r\f\v]+", " ", line).strip()
        if line:
            lines.append(line)
        elif lines and lines[-1] != "":
            lines.append("")
    return "\n".join(lines).strip()


def truncate(text: str | None, max_length: int = MAX_PREVIEW_LENGTH, suffix: str = "…") -> str:
    """Truncate ``text`` to at most ``max_length`` characters (suffix included)."""
    if not text:
        return ""
    if len(text) <= max_length:
        return text
    cut = text[: max_length - len(suffix)]
    space = max(cut.rfind(" "), cut.rfind("\n"))
    if space >= int(max_length * 0.6):
        cut = cut[:space]
    return cut.rstrip() + suffix


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _safe_url(url: Any) -> str | None:
    if isinstance(url, str) and url.startswith(("https://", "http://")):
        return url
    return None


# ---------------------------------------------------------------------------
# Datetime
# ---------------------------------------------------------------------------


def parse_canvas_datetime(value: str | datetime | None) -> datetime | None:
    """Parse a Canvas ISO-8601 timestamp into an aware UTC datetime."""
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_bangkok(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BANGKOK_TZ)


def format_thai_datetime(value: str | datetime | None) -> str:
    """Format as ``dd/mm/yyyy HH:MM น.`` in Asia/Bangkok (UTC+7)."""
    dt = parse_canvas_datetime(value)
    if dt is None:
        return "-"
    return to_bangkok(dt).strftime("%d/%m/%Y %H:%M") + " น."


def format_time_remaining(delta: timedelta) -> str:
    total = int(delta.total_seconds())
    if total <= 0:
        return "เลยกำหนดแล้ว"
    if total < 60:
        return "น้อยกว่า 1 นาที"
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts: list[str] = []
    if days:
        parts.append(f"{days} วัน")
    if hours:
        parts.append(f"{hours} ชั่วโมง")
    if not days and minutes:
        parts.append(f"{minutes} นาที")
    return "อีก " + " ".join(parts)


def activity_timestamp(item: dict[str, Any]) -> datetime:
    return (
        parse_canvas_datetime(item.get("updated_at"))
        or parse_canvas_datetime(item.get("created_at"))
        or _EPOCH
    )


def activity_sort_key(item: dict[str, Any]) -> tuple[datetime, str]:
    return activity_timestamp(item), str(item.get("id", ""))


# ---------------------------------------------------------------------------
# Embeds
# ---------------------------------------------------------------------------

TYPE_STYLES: dict[str, tuple[discord.Color, str]] = {
    "Announcement": (discord.Color.blue(), "ประกาศ"),
    "Submission": (discord.Color.green(), "การส่งงาน / ผลคะแนน"),
    "DiscussionTopic": (discord.Color.purple(), "กระทู้สนทนา"),
    "Message": (discord.Color.teal(), "ข้อความแจ้งเตือน"),
    "Conversation": (discord.Color.gold(), "กล่องข้อความ"),
}
DEFAULT_STYLE: tuple[discord.Color, str] = (discord.Color.blurple(), "การแจ้งเตือน")


def get_type_style(item_type: str | None) -> tuple[discord.Color, str]:
    return TYPE_STYLES.get(item_type or "", DEFAULT_STYLE)


def build_activity_embed(item: dict[str, Any], course_name: str | None = None) -> discord.Embed:
    item_type = item.get("type")
    color, label = get_type_style(item_type)

    title = item.get("title")
    if not title and isinstance(item.get("assignment"), dict):
        title = item["assignment"].get("name")
    title = _clip(str(title or label), 256)

    preview = truncate(html_to_text(item.get("message")), MAX_PREVIEW_LENGTH)
    url = _safe_url(item.get("html_url"))

    embed = discord.Embed(
        title=title,
        description=preview or "_(ไม่มีรายละเอียด)_",
        color=color,
        url=url,
    )
    embed.set_author(name=label)
    if course_name:
        embed.add_field(name="รายวิชา", value=_clip(course_name, 1024), inline=True)

    updated = activity_timestamp(item)
    embed.add_field(
        name="อัปเดตเมื่อ",
        value=format_thai_datetime(updated) if updated != _EPOCH else "-",
        inline=True,
    )

    if item_type == "Submission":
        score, grade = item.get("score"), item.get("grade")
        if score is not None or grade:
            embed.add_field(
                name="คะแนน", value=str(grade if grade else score), inline=True
            )

    if url:
        embed.add_field(name="ลิงก์", value=f"[เปิดใน Mango Canvas]({url})", inline=False)
    if updated != _EPOCH:
        embed.timestamp = updated
    embed.set_footer(text=FOOTER_TEXT)
    return embed


@dataclass(frozen=True)
class TodoAssignment:
    id: str
    name: str
    due_at: datetime | None
    url: str | None
    course: str | None
    points: float | None = None


def extract_todo_assignment(todo: Any) -> TodoAssignment | None:
    """Normalise a ``/users/self/todo`` item (assignment or quiz)."""
    if not isinstance(todo, dict):
        return None
    if isinstance(todo.get("assignment"), dict):
        src, prefix = todo["assignment"], ""
    elif isinstance(todo.get("quiz"), dict):
        src, prefix = todo["quiz"], "quiz-"
    else:
        return None
    raw_id = src.get("id")
    if raw_id is None:
        return None
    return TodoAssignment(
        id=f"{prefix}{raw_id}",
        name=str(src.get("name") or src.get("title") or "(ไม่มีชื่องาน)"),
        due_at=parse_canvas_datetime(src.get("due_at")),
        url=_safe_url(src.get("html_url")) or _safe_url(todo.get("html_url")),
        course=todo.get("context_name"),
        points=src.get("points_possible"),
    )


def upcoming_assignments(
    todos: Iterable[Any], now: datetime | None = None, *, include_undated: bool = True
) -> list[TodoAssignment]:
    """Future assignments sorted by due date (undated ones appended last)."""
    now = now or datetime.now(timezone.utc)
    dated: list[TodoAssignment] = []
    undated: list[TodoAssignment] = []
    seen: set[str] = set()
    for todo in todos:
        a = extract_todo_assignment(todo)
        if a is None or a.id in seen:
            continue
        seen.add(a.id)
        if a.due_at is None:
            undated.append(a)
        elif a.due_at > now:
            dated.append(a)
    dated.sort(key=lambda a: a.due_at)  # type: ignore[arg-type, return-value]
    return dated + (undated if include_undated else [])


def build_reminder_embed(
    assignment: TodoAssignment, threshold_hours: int, now: datetime | None = None
) -> discord.Embed:
    now = now or datetime.now(timezone.utc)
    urgent = threshold_hours <= 3
    embed = discord.Embed(
        title=_clip(assignment.name, 256),
        description=f"งานนี้จะถึงกำหนดส่งภายใน **{threshold_hours} ชั่วโมง** อย่าลืมส่งนะ!",
        color=discord.Color.red() if urgent else discord.Color.orange(),
        url=assignment.url,
    )
    embed.set_author(name=f"แจ้งเตือนกำหนดส่ง (เหลือไม่ถึง {threshold_hours} ชม.)")
    if assignment.course:
        embed.add_field(name="รายวิชา", value=_clip(assignment.course, 1024), inline=False)
    embed.add_field(name="กำหนดส่ง", value=format_thai_datetime(assignment.due_at), inline=True)
    if assignment.due_at:
        embed.add_field(
            name="เวลาที่เหลือ",
            value=format_time_remaining(assignment.due_at - now),
            inline=True,
        )
    if assignment.points is not None:
        embed.add_field(name="คะแนนเต็ม", value=f"{assignment.points:g}", inline=True)
    if assignment.url:
        embed.add_field(name="ลิงก์", value=f"[เปิดงาน]({assignment.url})", inline=False)
    embed.set_footer(text=FOOTER_TEXT)
    return embed


def build_due_list_embed(
    todos: Iterable[Any], now: datetime | None = None, *, limit: int = 10
) -> discord.Embed:
    now = now or datetime.now(timezone.utc)
    items = upcoming_assignments(todos, now)[:limit]
    embed = discord.Embed(title="งานที่ใกล้ถึงกำหนดส่ง", color=discord.Color.orange())
    if not items:
        embed.description = "ไม่มีงานค้างที่ใกล้ถึงกำหนดส่ง"
    else:
        embed.description = f"แสดง {len(items)} รายการ (เวลาประเทศไทย UTC+7)"
        for idx, a in enumerate(items, start=1):
            lines = [f"รายวิชา: {a.course}" if a.course else None]
            if a.due_at:
                lines.append(f"กำหนดส่ง: {format_thai_datetime(a.due_at)}")
                lines.append(f"เวลาที่เหลือ: {format_time_remaining(a.due_at - now)}")
            else:
                lines.append("กำหนดส่ง: ไม่มีกำหนดส่ง")
            if a.url:
                lines.append(f"[เปิดงาน]({a.url})")
            embed.add_field(
                name=_clip(f"{idx}. {a.name}", 256),
                value=_clip("\n".join(l for l in lines if l), 1024),
                inline=False,
            )
    embed.set_footer(text=FOOTER_TEXT)
    embed.timestamp = now
    return embed

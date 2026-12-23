from datetime import datetime, timedelta, timezone

import discord
import pytest

from src.formatter import (
    BANGKOK_TZ,
    MAX_PREVIEW_LENGTH,
    activity_sort_key,
    build_activity_embed,
    build_due_list_embed,
    build_reminder_embed,
    extract_todo_assignment,
    format_thai_datetime,
    format_time_remaining,
    get_type_style,
    html_to_text,
    parse_canvas_datetime,
    to_bangkok,
    truncate,
    upcoming_assignments,
)

NOW = datetime(2026, 12, 23, 6, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- HTML stripping
class TestHtmlToText:
    def test_strips_tags(self):
        assert html_to_text("<p>Hello <b>world</b></p>") == "Hello world"

    def test_decodes_entities(self):
        assert html_to_text("Tom &amp; Jerry&nbsp;&lt;3 &#3626;") == "Tom & Jerry <3 ส"

    def test_block_and_br_become_newlines(self):
        assert html_to_text("<p>Line 1</p><p>Line 2<br>Line 3</p>") == "Line 1\n\nLine 2\nLine 3"

    def test_list_items_get_bullets(self):
        assert html_to_text("<ul><li>A</li><li>B</li></ul>") == "• A\n• B"

    def test_removes_script_and_style(self):
        html = "<style>p{color:red}</style><p>Keep</p><script>alert('x')</script>"
        assert html_to_text(html) == "Keep"

    def test_collapses_whitespace(self):
        assert html_to_text("  a   \t b  \n\n\n\n c ") == "a b\n\nc"

    def test_thai_text_preserved(self):
        assert html_to_text("<div>ส่งงาน<strong>ภายใน</strong>วันศุกร์</div>") == "ส่งงานภายในวันศุกร์"

    @pytest.mark.parametrize("value", [None, ""])
    def test_empty(self, value):
        assert html_to_text(value) == ""


class TestTruncate:
    def test_short_text_unchanged(self):
        assert truncate("short") == "short"

    def test_exact_length_unchanged(self):
        text = "x" * MAX_PREVIEW_LENGTH
        assert truncate(text) == text

    def test_long_text_truncated_to_limit(self):
        text = "word " * 200
        result = truncate(text)
        assert len(result) <= MAX_PREVIEW_LENGTH
        assert result.endswith("…")
        assert not result.endswith(" …")

    def test_no_spaces_hard_cut(self):
        result = truncate("ก" * 1000, 350)
        assert len(result) == 350 and result.endswith("…")

    def test_custom_length(self):
        assert len(truncate("abcdefghij" * 5, 20)) <= 20

    def test_empty(self):
        assert truncate(None) == ""


# ---------------------------------------------------------------- datetime
class TestThaiDatetime:
    def test_utc_to_bangkok(self):
        assert format_thai_datetime("2026-12-23T06:50:00Z") == "23/12/2026 13:50 น."

    def test_crosses_midnight_and_year(self):
        assert format_thai_datetime("2026-12-31T20:30:00Z") == "01/01/2027 03:30 น."

    def test_other_offset_input(self):
        assert format_thai_datetime("2026-12-23T15:00:00+09:00") == "23/12/2026 13:00 น."

    def test_naive_treated_as_utc(self):
        assert format_thai_datetime(datetime(2026, 1, 5, 0, 0)) == "05/01/2026 07:00 น."

    def test_datetime_object(self):
        assert format_thai_datetime(NOW) == "23/12/2026 13:00 น."

    @pytest.mark.parametrize("value", [None, "", "not-a-date"])
    def test_invalid_returns_dash(self, value):
        assert format_thai_datetime(value) == "-"

    def test_to_bangkok_offset(self):
        bkk = to_bangkok(NOW)
        assert bkk.utcoffset() == timedelta(hours=7)
        assert bkk.tzinfo == BANGKOK_TZ
        assert bkk.hour == 13

    def test_parse_returns_aware_utc(self):
        dt = parse_canvas_datetime("2026-12-23T06:50:00Z")
        assert dt == datetime(2026, 12, 23, 6, 50, tzinfo=timezone.utc)

    @pytest.mark.parametrize(
        "delta, expected",
        [
            (timedelta(days=2, hours=3, minutes=15), "อีก 2 วัน 3 ชั่วโมง"),
            (timedelta(hours=5, minutes=30), "อีก 5 ชั่วโมง 30 นาที"),
            (timedelta(minutes=45), "อีก 45 นาที"),
            (timedelta(seconds=30), "น้อยกว่า 1 นาที"),
            (timedelta(seconds=-5), "เลยกำหนดแล้ว"),
        ],
    )
    def test_time_remaining(self, delta, expected):
        assert format_time_remaining(delta) == expected


# ---------------------------------------------------------------- embeds
class TestEmbeds:
    @pytest.mark.parametrize(
        "item_type, color",
        [
            ("Announcement", discord.Color.blue()),
            ("Submission", discord.Color.green()),
            ("DiscussionTopic", discord.Color.purple()),
            ("Message", discord.Color.teal()),
            ("Conversation", discord.Color.gold()),
            ("Unknown", discord.Color.blurple()),
            (None, discord.Color.blurple()),
        ],
    )
    def test_type_colors(self, item_type, color):
        assert get_type_style(item_type)[0] == color

    def test_activity_embed(self):
        item = {
            "id": 1,
            "type": "Announcement",
            "title": "Midterm",
            "message": "<p>" + "รายละเอียด " * 100 + "</p>",
            "html_url": "https://mango-cmu.instructure.com/courses/1/announcements/2",
            "updated_at": "2026-12-23T06:50:00Z",
            "course_id": 1,
        }
        embed = build_activity_embed(item, "CPE 101")
        assert embed.title == "Midterm"
        assert embed.color == discord.Color.blue()
        assert embed.url == item["html_url"]
        assert len(embed.description) <= MAX_PREVIEW_LENGTH
        values = {f.name: f.value for f in embed.fields}
        assert values["รายวิชา"] == "CPE 101"
        assert values["อัปเดตเมื่อ"] == "23/12/2026 13:50 น."

    def test_activity_embed_without_message_or_url(self):
        embed = build_activity_embed({"id": 2, "type": "Conversation", "title": None})
        assert embed.url is None
        assert embed.description

    def test_sort_key_oldest_first(self):
        items = [
            {"id": 2, "updated_at": "2026-12-23T08:00:00Z"},
            {"id": 1, "updated_at": "2026-12-23T07:00:00Z"},
            {"id": 3, "created_at": "2026-12-22T07:00:00Z"},
        ]
        assert [i["id"] for i in sorted(items, key=activity_sort_key)] == [3, 1, 2]


class TestTodo:
    def _todo(self, aid, hours, name="HW"):
        due = (NOW + timedelta(hours=hours)).isoformat().replace("+00:00", "Z")
        return {
            "type": "submitting",
            "context_name": "CPE 101",
            "assignment": {"id": aid, "name": name, "due_at": due,
                           "html_url": f"https://x.test/a/{aid}", "points_possible": 10},
        }

    def test_extract_assignment_and_quiz(self):
        a = extract_todo_assignment(self._todo(5, 2))
        assert a.id == "5" and a.course == "CPE 101" and a.points == 10
        q = extract_todo_assignment({"quiz": {"id": 9, "title": "Quiz 1", "due_at": None}})
        assert q.id == "quiz-9" and q.name == "Quiz 1" and q.due_at is None
        assert extract_todo_assignment({"type": "grading"}) is None

    def test_upcoming_sorted_and_filters_past(self):
        todos = [self._todo(1, 48), self._todo(2, 2), self._todo(3, -1), self._todo(2, 2)]
        assert [a.id for a in upcoming_assignments(todos, NOW)] == ["2", "1"]

    def test_due_list_embed_limit(self):
        todos = [self._todo(i, i + 1) for i in range(15)]
        embed = build_due_list_embed(todos, NOW, limit=10)
        assert len(embed.fields) == 10
        assert "อีก 1 ชั่วโมง" in embed.fields[0].value

    def test_due_list_empty(self):
        assert "ไม่มีงานค้าง" in build_due_list_embed([], NOW).description

    def test_reminder_embed_colors(self):
        a = extract_todo_assignment(self._todo(1, 2))
        assert build_reminder_embed(a, 3, NOW).color == discord.Color.red()
        assert build_reminder_embed(a, 24, NOW).color == discord.Color.orange()


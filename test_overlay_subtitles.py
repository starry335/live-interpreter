import overlay_style
from live_interpreter import (compose_live_subtitles, compose_live_units, draw_outlined_text,
                              resize_geometry, subtitle_spacing, visibility_progress)


def event(index: int, finalized_at: float) -> dict:
    return {
        "source": f"source {index}",
        "translated": f"translation {index}",
        "final": True,
        "finalized_at": finalized_at,
    }


events = [event(index, 100.0 + index) for index in range(6)]
text, source = compose_live_subtitles(events, 3, 6, 8.0, 800, now=107.0)
assert text.splitlines() == ["，".join(f"translation {index}" for index in range(6))]
assert source.splitlines() == ["source 4", "source 5"]

text, source = compose_live_subtitles(events, 3, 6, 8.0, 800, now=120.0)
assert text.splitlines() == ["，".join(f"translation {index}" for index in range(3, 6))]
assert source.splitlines() == ["source 4", "source 5"]
print("overlay subtitle retention: ok")

# A short punctuated fragment must still merge into the previous paragraph:
# ASR/MT punctuates every fragment, so a trailing 。 used to disable merging.
short_events = [
    {"source": "a", "translated": "买给我？", "final": True, "finalized_at": 100.0},
    {"source": "b", "translated": "吗？", "final": True, "finalized_at": 101.0},
]
text, _ = compose_live_subtitles(short_events, 2, 6, 8.0, 800, now=102.0)
assert text.splitlines() == ["买给我，吗？"], text

# A long, finished sentence still starts a new paragraph.
long_events = [
    {"source": "a", "translated": "这是一个足够长而且完整的句子。", "final": True, "finalized_at": 100.0},
    {"source": "b", "translated": "律。", "final": True, "finalized_at": 101.0},
]
text, _ = compose_live_subtitles(long_events, 2, 6, 8.0, 800, now=102.0)
assert text.splitlines() == ["这是一个足够长而且完整的句子。", "律。"], text
print("overlay short-fragment merge: ok")

# Never echo the Japanese transcript as the main subtitle while the Chinese
# translation is still pending: the 4-row view should simply keep the previous
# Chinese lines until the new translation exists.
pending = [{"source": "こんにちは、今日は晴れです。", "translated": "", "final": False}]
text, source = compose_live_subtitles(pending, 1, 6, 8.0, 800, now=101.0)
assert text == "", text
assert source == "こんにちは、今日は晴れです。", source
print("overlay pending: no Japanese echo: ok")

# Defensive: a raw Japanese string must never become a 4-row unit.
kana_units = [
    {"chunk": "a", "translated": "第一句。", "final": True, "finalized_at": 100.0},
    {"chunk": "b", "translated": "こんにちは。", "final": True, "finalized_at": 101.0},
]
assert [unit["key"] for unit in compose_live_units(kana_units, 4, 10.0, 360, now=102.0)] == ["a"]
print("live units: kana guard: ok")

assert resize_geometry("se", 100, 100, 980, 280, 120, 80) == (100, 100, 1100, 360)
assert resize_geometry("nw", 100, 100, 980, 280, 50, 30) == (150, 130, 930, 250)
assert resize_geometry("nw", 100, 100, 500, 200, 100, 80) == (120, 120, 480, 180)
print("overlay free resize: ok")

assert visibility_progress(True, 10.0, 10.0) == 0.0
assert abs(visibility_progress(True, 10.0, 10.075) - 0.5) < 1e-9
assert abs(visibility_progress(False, 10.0, 10.075) - 0.5) < 1e-9
assert visibility_progress(False, 10.0, 10.15) == 0.0
print("overlay control transition: ok")

assert subtitle_spacing(19) == (26, 9)
large_line_height, large_sentence_gap = subtitle_spacing(42)
assert large_line_height >= 56
assert large_sentence_gap >= 11
print("overlay dynamic spacing: ok")


class _FakeCanvas:
    def __init__(self):
        self.calls = []

    def create_text(self, *args, **kwargs):
        self.calls.append(kwargs)


canvas = _FakeCanvas()
draw_outlined_text(canvas, 0, 0, "字幕", None, "#FFFFFF", "#FFEE55", theme=2.0, rim=1.0)
colours = [call["fill"] for call in canvas.calls]
assert colours.count("#FFEE55") == 16
assert colours.count("#08080C") == 16
assert colours[-1] == "#FFFFFF"
assert len(canvas.calls) == 34

canvas = _FakeCanvas()
draw_outlined_text(canvas, 0, 0, "字幕", None, "#FFEE55", "#08080C", theme=2.0, rim=1.0, mode="light")
colours = [call["fill"] for call in canvas.calls]
assert colours.count("#08080C") == 16
assert colours[-1] == "#FFEE55"
assert len(canvas.calls) == 18

canvas = _FakeCanvas()
gradient_fill = overlay_style.gradient_color(0.0)
draw_outlined_text(canvas, 0, 0, "字幕", None, gradient_fill, "#08080C", theme=2.0, rim=1.0, mode="gradient")
assert len(canvas.calls) == 18
assert canvas.calls[-1]["fill"] == gradient_fill == "#FF7788"

canvas = _FakeCanvas()
draw_outlined_text(canvas, 0, 0, "原文", None, "#AEB4BD")
assert len(canvas.calls) == 6
assert canvas.calls[-1]["fill"] == "#AEB4BD"
print("overlay colour outline: ok")

# Sentence units for the alpha 4-row scrolling view: one unit per event,
# pending/empty translations skipped, oldest units dropped by char budget.
unit_events = [
    {"chunk": "a", "translated": "第一句。", "final": True, "finalized_at": 100.0},
    {"chunk": "b", "translated": "翻译中...", "final": False},
    {"chunk": "c", "translated": "第二句。", "final": True, "finalized_at": 101.0},
    {"chunk": "d", "translated": "第三句，还在写", "final": False, "finalized_at": None},
]
units = compose_live_units(unit_events, 4, 10.0, 360, now=102.0, merge_short_chars=0)
assert [unit["key"] for unit in units] == ["a", "c", "d"], units
assert units[-1]["final"] is False
print("live units: pending filter and order ok")

# Revision: the same sentence_id keeps its key and only its text changes, so
# the renderer replaces the row in place instead of re-ordering the block.
revision_events = [
    {"chunk": "a", "translated": "第一句。", "final": True, "finalized_at": 100.0},
    {"chunk": "b", "translated": "第二句初稿。", "final": True, "finalized_at": 101.0},
]
before = compose_live_units(revision_events, 4, 10.0, 360, now=102.0, merge_short_chars=0)
revision_events[1]["translated"] = "第二句定稿，内容更完整。"
after = compose_live_units(revision_events, 4, 10.0, 360, now=102.0, merge_short_chars=0)
assert [unit["key"] for unit in before] == [unit["key"] for unit in after]
assert after[1]["text"] == "第二句定稿，内容更完整。"
print("live units: revision replaces text in place: ok")

# Rolling: finished units are not expired by wall-clock age; they stay until
# newer units push them out.  A pending sentence must not blank the history.
old_final = [
    {"chunk": "a", "translated": "很久以前的一句。", "final": True, "finalized_at": 80.0},
    {"chunk": "b", "translated": "正在翻译的一句", "final": False, "finalized_at": None},
]
held = compose_live_units(old_final, 4, 10.0, 360, now=100.0, merge_short_chars=0)
assert [unit["key"] for unit in held] == ["a", "b"], held
assert compose_live_units(old_final, 4, 10.0, 360, now=85.0, merge_short_chars=0)[0]["key"] == "a"
# Character budget drops the oldest units, never a fragment of a unit.
many = [{"chunk": f"k{index}", "translated": "字" * 40, "final": True,
         "finalized_at": 100.0 + index} for index in range(5)]
capped = compose_live_units(many, 4, 30.0, 130, now=106.0, merge_short_chars=0)
assert 1 <= len(capped) <= 4 and all(len(unit["text"]) == 40 for unit in capped), capped
print("live units: hold and char budget ok")

# Very short VAD fragments do not get their own row; they fold into the
# neighbouring full sentence so a long sentence isn't pushed away by "呃。".
fragment_events = [
    {"chunk": "f1", "translated": "这是一句很长的话。", "final": True, "finalized_at": 10.0},
    {"chunk": "f2", "translated": "呃？", "final": True, "finalized_at": 11.0},
    {"chunk": "f3", "translated": "嗯。", "final": True, "finalized_at": 12.0},
    {"chunk": "f4", "translated": "又一句很长的话。", "final": True, "finalized_at": 13.0},
]
merged_units = compose_live_units(fragment_events, 4, 30.0, 1200, now=14.0,
                                  merge_short_chars=4)
assert [unit["key"] for unit in merged_units] == ["f1", "f4"], merged_units
assert "呃？嗯。" in merged_units[0]["text"]
print("overlay short VAD fragments fold into neighbours: ok")

# Pending Japanese source shows placeholder dots; when Chinese arrives the
# placeholder is replaced, never leaking the Japanese source.
pending_events = [
    {"chunk": "done", "translated": "第一句。", "source": "前の文", "final": True,
     "finalized_at": 1.0},
    {"chunk": "live", "source": "ゆのちゃんが来た", "translated": "", "final": False},
]
pending_units = compose_live_units(pending_events, 4, 30.0, 1200, now=2.0,
                                   merge_short_chars=0, pending_dots=True)
assert pending_units[-1]["text"] == "第一句。", pending_units
assert pending_units[-1]["heartbeat"] >= 1, pending_units
pending_events[-1]["translated"] = "由乃酱来了"
pending_events[-1]["final"] = True
resolved_units = compose_live_units(pending_events, 4, 30.0, 1200, now=3.0,
                                    merge_short_chars=0, pending_dots=True)
assert not any(unit.get("heartbeat") for unit in resolved_units), resolved_units
assert "由乃酱来了" in resolved_units[-1]["text"]
print("overlay pending heartbeat dots appear then replace: ok")

"""
tests/test_lesson_engine.py
──────────────────────────────
Covers topic lookup (incl. the oop/loop keyword-collision regression),
Quiz mode's state machine, and Progress tracking's persistence.
"""
import json
import tempfile
from pathlib import Path

import pytest

from LessonCodePython.lesson_engine import (
    LessonEngine, TOPIC_ORDER, TOPIC_TITLES, TOPIC_ICONS, topic_label,
)
from LessonCodePython.theme import C


@pytest.fixture(autouse=True)
def fixed_quiz_order(request, monkeypatch):
    """Keep quiz questions in file order, so tests know the answers.
    Tests marked `shuffled` use the real, random order."""
    if "shuffled" not in request.keywords:
        monkeypatch.setattr(LessonEngine, "_shuffled", staticmethod(list))


@pytest.fixture
def engine():
    """A LessonEngine with progress AND quiz-history written to
    throwaway temp files, so tests never touch the real
    ~/.nexus_ai/progress.json or quiz_history.json."""
    tmp = Path(tempfile.mkdtemp())
    return LessonEngine(
        progress_path=tmp / "progress.json",
        quiz_history_path=tmp / "quiz_history.json",
    )


# ── Topic lookup ──────────────────────────────────────────────────────────
def test_exact_key_lookup(engine):
    result = engine.get_response("basic")
    assert "Basic Python" in result


def test_exact_key_lookup_is_case_insensitive(engine):
    result = engine.get_response("Basic")
    assert "Basic Python" in result


@pytest.mark.parametrize("phrase", [
    "explain for loop",
    "for loop please",
    "a for loop example",
])
def test_loop_phrases_never_match_oop(engine, phrase):
    """Regression: 'loop' contains 'oop' as a substring, which used to
    wrongly route these into the OOP lesson instead of Loop."""
    result = engine.get_response(phrase)
    assert "Loop" in result
    assert "OOP" not in result


@pytest.mark.parametrize("phrase", [
    "explain oop please", "what is oop for", "class", "object", "inherit",
])
def test_real_oop_queries_still_match_oop(engine, phrase):
    result = engine.get_response(phrase)
    assert "OOP" in result


def test_unknown_input_falls_back_gracefully(engine):
    result = engine.get_response("asdkfjaslkdfj")
    assert isinstance(result, str)
    assert result  # non-empty


# ── Quiz mode ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("command", ["/quiz", "quiz", "/quiz list", "/quiz topics", "/quiz ?"])
def test_quiz_list_shows_every_lesson(engine, command):
    result = engine.get_response(command)
    assert "1. 🔰 Basic Python" in result
    assert "11. 🏛 OOP" in result
    assert engine._quiz_state is None   # just a menu, no quiz started


def test_quiz_start_presents_first_question(engine):
    result = engine.get_response("/quiz basic")
    assert "សំណួរ" in result
    assert "A." in result and "B." in result


def test_quiz_correct_answer_increments_score(engine):
    engine.get_response("/quiz basic")
    result = engine.get_response("B")  # basic Q1: answer index 1 = B
    assert "ត្រឹមត្រូវ" in result
    assert "សំណួរ 2/10" in result  # advances to the next question


def test_quiz_wrong_answer_shows_correct_one(engine):
    engine.get_response("/quiz basic")
    result = engine.get_response("A")  # basic Q1 answer is B -> wrong
    assert "មិនត្រឹមត្រូវ" in result
    assert "សំណួរ 2/10" in result


@pytest.mark.parametrize("bad", ["Z", "E", "hello", "AB", ""])
def test_quiz_invalid_answer_asks_again(engine, bad):
    """A non-letter answer re-asks the same question: no score lost,
    no skipping ahead."""
    engine.get_response("/quiz basic")
    result = engine.get_response(bad)
    assert "សូមឆ្លើយតែអក្សរ" in result
    assert "សំណួរ 1/10" in result
    # The quiz is still on Q1, so a correct answer now still scores.
    assert "សំណួរ 2/10" in engine.get_response("B")


def test_quiz_completes_with_final_score(engine):
    engine.get_response("/quiz basic")
    result = _answer_all(engine, correct=True)
    assert "Quiz 🔰 Basic Python បញ្ចប់" in result
    assert "10/10" in result


def test_quiz_stop_mid_quiz(engine):
    engine.get_response("/quiz basic")
    result = engine.get_response("/stop")
    assert "បញ្ឈប់" in result


def test_quiz_unknown_topic(engine):
    result = engine.get_response("/quiz not_a_real_topic")
    assert "គ្មាន Quiz" in result


def test_quiz_state_does_not_leak_into_next_lookup(engine):
    engine.get_response("/quiz basic")
    _answer_all(engine)  # quiz finishes
    result = engine.get_response("loop")
    assert "Loop" in result


@pytest.mark.parametrize("topic", [
    "basic", "variables", "operators", "conditional", "loop", "array",
    "function", "data_structures", "functions_advanced", "file_handling", "oop",
])
def test_every_topic_has_a_working_quiz(engine, topic):
    result = engine.get_response(f"/quiz {topic}")
    assert "សំណួរ" in result
    engine.get_response("/stop")


# ── Progress tracking ─────────────────────────────────────────────────────
def test_progress_starts_empty(engine):
    result = engine.get_response("/progress")
    assert "0/11" in result


def test_viewing_a_topic_marks_it_complete(engine):
    engine.get_response("basic")
    rows = {r["key"]: r for r in engine.progress_rows()}
    assert rows["basic"]["done"] is True
    assert rows["loop"]["done"] is False
    assert "1/11" in engine.get_response("/progress")


def test_progress_persists_across_engine_instances():
    progress_path = Path(tempfile.mkdtemp()) / "progress.json"
    e1 = LessonEngine(progress_path=progress_path)
    e1.get_response("basic")
    e1.get_response("loop")

    e2 = LessonEngine(progress_path=progress_path)
    result = e2.get_response("/progress")
    done = {r["key"] for r in e2.progress_rows() if r["done"]}
    assert done == {"basic", "loop"}
    assert "2/11" in result


def test_progress_file_is_valid_json_on_disk():
    progress_path = Path(tempfile.mkdtemp()) / "progress.json"
    e = LessonEngine(progress_path=progress_path)
    e.get_response("variables")
    data = json.loads(progress_path.read_text(encoding="utf-8"))
    assert "variables" in data["completed"]


def test_keyword_match_also_marks_progress(engine):
    engine.get_response("explain for loop")  # keyword match, not exact key
    assert {r["key"] for r in engine.progress_rows() if r["done"]} == {"loop"}


# ── Quiz history + export report ──────────────────────────────────────────
def test_completing_a_quiz_records_history(engine):
    engine.get_response("/quiz basic")
    _answer_all(engine, correct=True)  # finishes the 10-question quiz
    assert len(engine.quiz_history) == 1
    attempt = engine.quiz_history[0]
    assert attempt["topic"] == "basic"
    assert attempt["score"] == 10
    assert attempt["total"] == 10


def test_stopping_a_quiz_early_does_not_record_history(engine):
    engine.get_response("/quiz basic")
    engine.get_response("B")
    engine.get_response("/stop")
    assert engine.quiz_history == []


def test_quiz_history_persists_across_engine_instances():
    tmp = Path(tempfile.mkdtemp())
    e1 = LessonEngine(progress_path=tmp / "p.json", quiz_history_path=tmp / "qh.json")
    e1.get_response("/quiz basic")
    _answer_all(e1)

    e2 = LessonEngine(progress_path=tmp / "p.json", quiz_history_path=tmp / "qh.json")
    assert len(e2.quiz_history) == 1
    assert e2.quiz_history[0]["topic"] == "basic"


def test_export_report_writes_csv(engine, tmp_path):
    engine.get_response("basic")  # marks progress
    engine.get_response("/quiz loop")
    _answer_all(engine, correct=True)  # completes a quiz -> history entry

    out = tmp_path / "report.csv"
    ok = engine.export_report(str(out))
    assert ok is True
    content = out.read_text(encoding="utf-8")
    assert "=== Progress ===" in content
    assert "basic,Yes" in content
    assert "=== Quiz History ===" in content
    assert "loop" in content
    assert ",10,10" in content  # score,total


def test_export_report_handles_bad_path_gracefully(engine):
    bad_path = "/nonexistent_dir_xyz/report.csv"
    ok = engine.export_report(bad_path)
    assert ok is False


# ── Topic matching: longest keyword wins ─────────────────────────────────
@pytest.mark.parametrize("text, topic", [
    ("Explain functions for beginners", "function"),   # not loop ("for")
    ("if you can, explain lists", "array"),             # not conditional ("if")
    ("how to open a file", "file_handling"),            # used to hit the fallback
    ("what is a for loop", "loop"),
    ("Explain Python data structures: list, tuple, set, dictionary", "data_structures"),
    ("Explain Python advanced functions: args kwargs lambda", "functions_advanced"),
])
def test_longest_keyword_wins(engine, text, topic):
    expected = engine._render(engine.lessons[topic])
    assert engine.get_response(text) == expected


# ── One topic name everywhere ────────────────────────────────────────────
@pytest.mark.parametrize("key", TOPIC_ORDER)
def test_lesson_heading_matches_topic_label(engine, key):
    """Each lesson heading in lessons.json starts with the same
    "<icon> <title>" used by progress, quiz and the /start menu."""
    heading = engine.lessons[key]["theory"].splitlines()[0]
    assert heading.startswith(topic_label(key)), heading


def test_every_topic_has_title_and_icon():
    assert set(TOPIC_TITLES) == set(TOPIC_ORDER) == set(TOPIC_ICONS)


def test_start_menu_lists_every_topic_by_label(engine):
    menu = engine.get_response("/start")
    for num, key in enumerate(TOPIC_ORDER, start=1):
        assert f"{num}. {topic_label(key)}" in menu


def test_progress_shows_labels_not_raw_keys(engine):
    result = engine.get_response("/progress")
    assert "functions_advanced" not in result
    assert "🔧 Functions Advanced" in result
    assert ">9.<" in result


def test_progress_shows_best_quiz_score(engine):
    engine.get_response("/quiz basic")
    _answer_all(engine, correct=True)
    rows = {r["key"]: r for r in engine.progress_rows()}
    assert rows["basic"]["best"] == 100
    assert rows["loop"]["best"] is None
    assert ">100%<" in engine.get_response("/progress")


def test_quiz_header_uses_label(engine):
    result = engine.get_response("/quiz functions_advanced")
    assert result.startswith("📝 Quiz: 🔧 Functions Advanced")


def test_quiz_stop_names_the_topic(engine):
    engine.get_response("/quiz loop")
    assert "🔁 Loop" in engine.get_response("/stop")


# ── /quiz accepts the names people actually type ─────────────────────────
@pytest.mark.parametrize("command, topic", [
    ("/quiz 5", "loop"),                         # number from the list
    ("/quiz5", "loop"),
    ("/quiz 11", "oop"),
    ("/quiz Loops", "loop"),                     # plural / capitals
    ("/quiz for loop", "loop"),                  # keyword
    ("/quiz data structures", "data_structures"),
    ("/quiz Functions Advanced", "functions_advanced"),
    ("/quiz file handling", "file_handling"),
    ("/quiz file-handling", "file_handling"),
    ("/quiz Basic Python", "basic"),             # displayed title
    ("/quiz Variables & Data Types", "variables"),
    ("/quiz 🔁 Loop", "loop"),                   # title copied with its icon
    ("quiz loop", "loop"),                       # without the slash
    ("quiz me on classes", "oop"),
])
def test_quiz_accepts_names_numbers_and_keywords(engine, command, topic):
    result = engine.get_response(command)
    assert result.startswith(f"📝 Quiz: {topic_label(topic)}"), result


@pytest.mark.parametrize("bad", ["/quiz 0", "/quiz 99", "/quiz pizza"])
def test_unknown_quiz_shows_the_numbered_list(engine, bad):
    result = engine.get_response(bad)
    assert "គ្មាន Quiz" in result
    assert "5. 🔁 Loop" in result


def test_quiz_command_mid_quiz_switches_quiz(engine):
    engine.get_response("/quiz loop")
    result = engine.get_response("/quiz oop")
    assert result.startswith("📝 Quiz: 🏛 OOP")


@pytest.mark.parametrize("text, topic", [
    ("data structures", "data_structures"),
    ("Functions Advanced", "functions_advanced"),
    ("Basic Python", "basic"),
    ("File Handling", "file_handling"),
])
def test_typing_a_lesson_name_opens_it(engine, text, topic):
    assert engine.get_response(text) == engine._render(engine.lessons[topic])


# ── Helpers ──────────────────────────────────────────────────────────────
def _answer_all(engine, correct=True):
    """Answer every remaining question (right or wrong); return the last reply."""
    reply = ""
    while engine._quiz_state is not None:
        q = engine._quiz_state["questions"][engine._quiz_state["index"]]
        right = "ABCD"[q["answer"]]
        wrong = "ABCD"[(q["answer"] + 1) % len(q["options"])]
        reply = engine.get_response(right if correct else wrong)
    return reply


# ── /progress card ───────────────────────────────────────────────────────
def test_progress_rows_follow_topic_order(engine):
    rows = engine.progress_rows()
    assert [r["key"] for r in rows] == TOPIC_ORDER
    assert [r["num"] for r in rows] == list(range(1, 12))
    assert all(r["label"] == topic_label(r["key"]) for r in rows)


def test_progress_card_is_rich_text_with_every_lesson(engine):
    result = engine.get_response("/progress")
    assert result.startswith("<p")                  # rendered as HTML by Qt
    assert "Variables &amp; Data Types" in result   # "&" escaped
    for row in engine.progress_rows():
        assert f">{row['num']}.<" in result


def test_progress_card_title_and_tip(engine):
    engine.get_response("basic")
    result = engine.get_response("/progress")
    assert "📊 របាយការណ៍នៃការសិក្សា" in result
    assert "មេរៀនបន្ទាប់" not in result          # next-lesson line removed
    tip = "👉 វាយឈ្មោះ ឬចុចមេរៀននៅ Sidebar ដើម្បីរៀន និងធ្វើតេស្ត /quiz = បញ្ជី Quiz"
    plain = result.replace("\u2060", "").replace("&nbsp;", " ")
    assert tip in plain


def test_progress_card_congratulates_when_all_done(engine):
    for key in TOPIC_ORDER:
        engine.get_response(key)
    result = engine.get_response("/progress")
    assert "11/11" in result and "100%" in result
    assert "អបអរសាទរ" in result
    assert "មេរៀនបន្ទាប់" not in result


def test_progress_card_stats(engine):
    engine.get_response("/quiz basic")
    _answer_all(engine, correct=True)    # 100%
    engine.get_response("/quiz loop")
    _answer_all(engine, correct=False)   # 0%
    s = engine.report_summary()
    assert (s["quiz_topics_done"], s["best_average_pct"]) == (2, 50)
    result = engine.get_response("/progress")
    assert ">2/11<" in result     # quizzes per lesson, like "lessons done"
    assert ">50%<" in result


def test_progress_card_counts_retakes_once_and_uses_best_score(engine):
    """Taking the same lesson's quiz twice counts as 1 lesson, and the
    average uses that lesson's best score (the "best quiz" column)."""
    engine.get_response("/quiz basic")
    _answer_all(engine, correct=False)   # 0%
    engine.get_response("/quiz basic")
    _answer_all(engine, correct=True)    # 100%
    s = engine.report_summary()
    assert s["quizzes_taken"] == 2                 # attempts (Quiz History)
    assert s["quiz_topics_done"] == 1              # lessons
    assert s["best_average_pct"] == 100            # best, not (0 + 100) / 2
    result = engine.get_response("/progress")
    assert ">1/11<" in result and ">100%<" in result


@pytest.mark.parametrize("pct, color_key", [(100, "green"), (60, "amber"), (40, "red")])
def test_progress_score_colors(engine, pct, color_key):
    engine.quiz_history = [{"timestamp": "x", "topic": "basic",
                            "score": round(pct * 5 / 100), "total": 5}]
    result = engine.get_response("/progress")
    color = {"green": C["accent_green"], "amber": "#f59e0b", "red": "#ef4444"}[color_key]
    assert f'<b style="color:{color};">{pct}%</b>' in result


# ── Quiz content: 10 questions per lesson ─────────────────────────────────
@pytest.mark.parametrize("topic", TOPIC_ORDER)
def test_every_lesson_has_10_valid_questions(engine, topic):
    questions = engine.quizzes[topic]
    assert len(questions) == 10
    for q in questions:
        assert q["question"].strip() and q["explain"].strip()
        assert len(q["options"]) == 4
        assert len(set(q["options"])) == 4           # no duplicate options
        assert 0 <= q["answer"] < 4


def test_no_question_is_repeated():
    texts = [q["question"] for qs in LessonEngine().quizzes.values() for q in qs]
    assert len(texts) == len(set(texts))


@pytest.mark.parametrize("topic", TOPIC_ORDER)
def test_every_lesson_quiz_can_be_completed(engine, topic):
    engine.get_response(f"/quiz {topic}")
    assert "សំណួរ 1/10" in engine._present_question()
    assert "ពិន្ទុ: 10/10" in _answer_all(engine, correct=True)


def test_old_mixed_quiz_history_is_ignored(tmp_path):
    """History saved by the removed 15-question quiz (topic "all") is
    dropped on load, so it can't skew the progress stats."""
    path = tmp_path / "qh.json"
    path.write_text(json.dumps({"attempts": [
        {"timestamp": "x", "topic": "all", "score": 15, "total": 15},
        {"timestamp": "y", "topic": "loop", "score": 2, "total": 5},
    ]}), encoding="utf-8")
    e = LessonEngine(progress_path=tmp_path / "p.json", quiz_history_path=path)
    assert [a["topic"] for a in e.quiz_history] == ["loop"]
    assert e.report_summary()["quizzes_taken"] == 1


def test_progress_mid_quiz_keeps_quiz_going(engine):
    engine.get_response("/quiz loop")
    result = engine.get_response("/progress")
    assert "របាយការណ៍នៃការសិក្សា" in result and "នៅបន្ត" in result
    assert engine._quiz_state["index"] == 0          # nothing skipped
    assert "សំណួរ 2/10" in engine.get_response("C")    # loop Q1 answer is C


# ── Reset Progress clears everything the report shows ───────────────────
def test_reset_clears_quiz_history_and_report(tmp_path):
    e = LessonEngine(progress_path=tmp_path / "p.json",
                     quiz_history_path=tmp_path / "q.json")
    e.get_response("basic")
    e.get_response("/quiz basic")
    _answer_all(e, correct=True)
    e.get_response("/quiz loop")      # a quiz still in progress
    assert e.quiz_history and e.progress

    e.reset_progress()

    assert e.progress == set() and e.quiz_history == []
    assert e._quiz_state is None
    s = e.report_summary()
    assert (s["done"], s["quizzes_taken"], s["average_pct"]) == (0, 0, None)
    assert s["best_by_topic"] == {}
    assert "No quizzes taken yet" in e.build_report_html()

    # And it stays cleared after restarting the app.
    e2 = LessonEngine(progress_path=tmp_path / "p.json",
                      quiz_history_path=tmp_path / "q.json")
    assert e2.progress == set() and e2.quiz_history == []


def test_quiz_answers_are_spread_over_abcd():
    """The correct answer shouldn't almost always be the same letter."""
    answers = [q["answer"] for qs in LessonEngine().quizzes.values() for q in qs]
    for letter in range(4):
        assert answers.count(letter) >= len(answers) // 8


def test_progress_stat_values_share_one_style(engine):
    """The 3 numbers (lessons, quizzes, average) look the same: no box
    is bold while the others aren't."""
    result = engine.get_response("/progress")
    from LessonCodePython.lesson_engine import STAT_FONT
    assert STAT_FONT.startswith("Consolas")   # "1" with a flat base
    style = f"font-family:{STAT_FONT}; font-size:16pt; font-weight:400;"
    assert result.count(style) == 3          # same font, size, weight
    # each number is its own paragraph, not sharing a line with its label
    assert result.count('<br>') == 0
    assert "ពិន្ទុមធ្យមសរុប" in result.replace("\u200b", "")


def test_progress_table_headings(engine):
    result = engine.get_response("/progress")
    assert "<b>មេរៀនមានដូចខាងក្រោម៖</b>" in result.replace("\u200b", "")
    assert "<b>ចំនួនភាគរយនៃការតេស្ត</b>" in result.replace("\u200b", "")


def test_quiz_header_is_one_line_with_question_number(engine):
    result = engine.get_response("/quiz variables")
    first, blank = result.splitlines()[:2]
    assert first == "📝 Quiz: 📦 Variables & Data Types (សំណួរ 1/10)"
    assert blank == ""
    assert "❓" not in result


@pytest.mark.parametrize("topic", TOPIC_ORDER)
def test_lesson_bullets_start_with_khmer(engine, topic):
    """The "•" is drawn with the font of the word after it, so a bullet
    before an English word sat at a different spot than one before a
    Khmer word. Every bullet line starts with a Khmer word."""
    import re
    for line in engine.lessons[topic]["theory"].splitlines():
        m = re.match(r"^\s*• (.)", line)
        if m:
            assert "ក" <= m.group(1) <= "៿", line


# ── Stopping a quiz ──────────────────────────────────────────────────────
@pytest.mark.parametrize("word", ["/stop", "stop", "STOP", "ឈប់", "/exit"])
def test_stop_words_end_the_quiz(engine, word):
    engine.get_response("/quiz loop")
    result = engine.get_response(word)
    assert result.startswith("🛑 បញ្ឈប់ Quiz 🔁 Loop។")
    assert engine._quiz_state is None


def test_cancel_quiz_used_by_clear_chat(engine):
    """Clear Chat ends the quiz: the next "A" is not a quiz answer."""
    engine.get_response("/quiz loop")
    for _ in range(4):
        engine.get_response("A")
    saved = engine.cancel_quiz()
    assert saved["index"] == 4 and engine._quiz_state is None
    assert "សំណួរ" not in engine.get_response("A")
    assert engine.quiz_history == []          # not saved as an attempt
    assert engine.cancel_quiz() is None       # nothing left to cancel


def test_restore_quiz_used_by_undo(engine):
    """Undo after Clear Chat continues at the same question and score."""
    engine.get_response("/quiz loop")
    engine.get_response("C")                  # loop Q1 answer is C
    saved = engine.cancel_quiz()
    engine.restore_quiz(saved)
    assert engine._quiz_state["index"] == 1
    assert engine._quiz_state["score"] == 1
    engine.restore_quiz(None)                 # no quiz to restore: no change
    assert engine._quiz_state["index"] == 1


# ── Final Projects: project ideas, not a lesson ─────────────────────────
@pytest.mark.parametrize("command", ["Final Projects", "/projects", "project", "គម្រោង"])
def test_final_projects_list(engine, command):
    result = engine.get_response(command)
    assert result.startswith("🏆 Final Projects")
    for name in ("Simple Calculator", "To-Do List", "Student Grade Manager"):
        assert name in result


def test_final_projects_not_counted_as_lesson_or_quiz(engine):
    engine.get_response("Final Projects")
    engine.get_response("/projects")
    s = engine.report_summary()
    assert engine.progress == set()
    assert (s["done"], s["total"]) == (0, 11)        # still 11 lessons
    assert "គ្មាន Quiz" in engine.get_response("/quiz projects")
    assert "Final Projects" not in engine.get_response("/progress")
    assert "Final Projects" not in engine.build_report_html()


def test_final_projects_has_no_answer_code(engine):
    """Students build the projects themselves: no solution code."""
    assert "```" not in engine.get_response("/projects")


# ── Final Projects: sample code (/solution_<name>) ──────────────────────
@pytest.mark.parametrize("command", ["/solution_calculator", "/solution calculator",
                                     "/SOLUTION_Calculator", "/solution simple calculator",
                                     "/solution_simple_calculator"])
def test_solution_shows_full_code(engine, command):
    result = engine.get_response(command)
    assert result.startswith("🧮 Simple Calculator: កូដគំរូ")
    assert "សាកសរសេរដោយខ្លួនឯងសិន" in result
    assert "```python\ndef calculate(a, b, op):" in result


def test_solution_code_is_valid_python(engine):
    import ast
    for entry in engine.lessons["/solutions"].values():
        ast.parse(entry["code"])


def test_solution_calculator_runs(engine, monkeypatch, capsys):
    answers = iter(["8", "+", "2", "y", "9", "/", "0", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    exec(engine.lessons["/solutions"]["calculator"]["code"], {})
    out = capsys.readouterr().out
    assert "លទ្ធផល: 10.0" in out
    assert "មិនអាចចែកនឹង 0" in out


@pytest.mark.parametrize("command", ["/solution_guess", "/solution guess the number"])
def test_solution_guess_shows_code(engine, command):
    result = engine.get_response(command)
    assert result.startswith("🎯 Guess the Number: កូដគំរូ")
    assert "random.randint(1, 100)" in result


def test_solution_guess_runs(engine, monkeypatch, capsys):
    import random
    monkeypatch.setattr(random, "randint", lambda a, b: 42)
    answers = iter(["150", "90", "10", "42"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    exec(engine.lessons["/solutions"]["guess"]["code"], {})
    out = capsys.readouterr().out
    assert "សូមទាយលេខពី 1 ដល់ 100" in out
    assert "ធំពេក" in out and "តូចពេក" in out
    assert "អ្នកទាយ 3 ដង" in out              # 150 is out of range: not counted


@pytest.mark.parametrize("command", ["/solution_temperature", "/solution temperature converter"])
def test_solution_temperature_shows_code(engine, command):
    result = engine.get_response(command)
    assert result.startswith("🌡️ Temperature Converter: កូដគំរូ")
    assert "def c_to_f(c):" in result and "def f_to_c(f):" in result


def test_solution_temperature_runs(engine, monkeypatch, capsys):
    answers = iter(["1", "100", "2", "98.6", "5", "3"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    exec(engine.lessons["/solutions"]["temperature"]["code"], {})
    out = capsys.readouterr().out
    assert "100.0°C = 212.0°F" in out
    assert "98.6°F = 37.0°C" in out
    assert "សូមជ្រើសរើស 1, 2 ឬ 3" in out
    assert "លាហើយ" in out


@pytest.mark.parametrize("command", ["/solution_todo", "/solution to-do list", "/solution_to_do_list"])
def test_solution_todo_shows_code(engine, command):
    result = engine.get_response(command)
    assert result.startswith("✅ To-Do List: កូដគំរូ")
    assert "def save_tasks(tasks):" in result


def _run_todo(engine, monkeypatch, answers):
    answers = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    exec(engine.lessons["/solutions"]["todo"]["code"], {})


def test_solution_todo_runs_and_saves(engine, monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)                    # todo.txt goes in a temp folder
    _run_todo(engine, monkeypatch, ["1", "2", "Learn Python", "2", "", "2", "Homework",
                                    "3", "9", "3", "1", "4"])
    out = capsys.readouterr().out
    assert "មិនទាន់មានការងារទេ" in out
    assert "សូមសរសេរការងារ" in out               # empty task is not added
    assert "លេខនេះមិនមានទេ" in out
    assert "បានលុប: Learn Python" in out
    assert (tmp_path / "todo.txt").read_text(encoding="utf-8") == "Homework\n"

    _run_todo(engine, monkeypatch, ["1", "4"])     # run again: loads from the file
    assert "1. Homework" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["/solution_contact", "/solution contact book"])
def test_solution_contact_shows_code(engine, command):
    result = engine.get_response(command)
    assert result.startswith("📒 Contact Book: កូដគំរូ")
    assert "def load_contacts():" in result


def _run_contact(engine, monkeypatch, answers):
    answers = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    exec(engine.lessons["/solutions"]["contact"]["code"], {})


def test_solution_contact_runs_and_saves(engine, monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)                    # contacts.txt goes in a temp folder
    _run_contact(engine, monkeypatch, [
        "1",
        "2", "Dara", "012111222",
        "2", "Dara", "099",                        # same name: not added
        "2", "Sokha", "",                          # no phone: not added
        "2", "Sokha", "098765432",
        "3", "ok",                                 # part of a name
        "3", "Zz",
        "4", "Dara", "011333444",
        "5", "Sokha",
        "5", "Nobody",
        "7", "6"])
    out = capsys.readouterr().out
    assert "មិនទាន់មាន contact" in out
    assert "ឈ្មោះនេះមានរួចហើយ" in out
    assert "សូមបញ្ចូលទាំងឈ្មោះ" in out
    assert "👤 Sokha: 098765432" in out
    assert "រកមិនឃើញទេ" in out
    assert "បានលុប: Sokha" in out
    assert "រកមិនឃើញឈ្មោះនេះទេ" in out
    assert (tmp_path / "contacts.txt").read_text(encoding="utf-8") == "Dara,011333444\n"

    _run_contact(engine, monkeypatch, ["1", "6"])  # run again: loads from the file
    assert "👤 Dara: 011333444" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["/solution_quiz", "/solution quiz", "/solution quiz game"])
def test_solution_quiz_shows_code(engine, command):
    result = engine.get_response(command)
    assert result.startswith("🧠 Quiz Game: កូដគំរូ")
    assert "questions = [" in result
    assert engine._quiz_state is None              # not the app's own /quiz


def _run_quiz_game(engine, monkeypatch, answers):
    answers = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    exec(engine.lessons["/solutions"]["quiz"]["code"], {})


def test_solution_quiz_runs(engine, monkeypatch, capsys):
    _run_quiz_game(engine, monkeypatch, ["b", "x", "A", "A", "c", "B"])
    out = capsys.readouterr().out
    assert "សូមវាយតែ A, B, C ឬ D" in out           # "x" asks again
    assert "ចម្លើយត្រូវគឺ D" in out
    assert "4/5 (80%)" in out and "ល្អណាស់" in out


def test_solution_quiz_all_correct(engine, monkeypatch, capsys):
    _run_quiz_game(engine, monkeypatch, ["B", "A", "D", "C", "B"])
    out = capsys.readouterr().out
    assert "5/5 (100%)" in out and "ត្រូវទាំងអស់" in out


@pytest.mark.parametrize("command", ["/solution_grade", "/solution student grade manager"])
def test_solution_grade_shows_code(engine, command):
    result = engine.get_response(command)
    assert result.startswith("🎓 Student Grade Manager: កូដគំរូ")
    assert "class Student:" in result


def _run_grade(engine, monkeypatch, answers):
    answers = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    exec(engine.lessons["/solutions"]["grade"]["code"], {})


def test_solution_grade_runs_and_saves(engine, monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)                    # students.txt goes in a temp folder
    _run_grade(engine, monkeypatch, [
        "1",
        "2", "Dara", "95",
        "2", "Sokha", "150", "55",                 # 150 is out of range: asked again
        "2", "Vanna", "70",
        "3", "Dara", "71",
        "3", "Nobody",
        "2", "Dara",                               # same name: not added
        "1", "4"])
    out = capsys.readouterr().out
    assert "មិនទាន់មានសិស្សទេ" in out
    assert "ពិន្ទុត្រូវនៅចន្លោះ 0 ដល់ 100" in out
    assert "Dara: ពិន្ទុ [95, 71] មធ្យម 83.0 និទ្ទេស A" in out
    assert "Vanna: ពិន្ទុ [70] មធ្យម 70.0 និទ្ទេស B" in out
    assert "Sokha: ពិន្ទុ [55] មធ្យម 55.0 និទ្ទេស C" in out
    assert "រកមិនឃើញសិស្សនេះទេ" in out
    assert "សិស្សនេះមានរួចហើយ" in out
    assert (tmp_path / "students.txt").read_text(encoding="utf-8") == \
        "Dara,95,71\nSokha,55\nVanna,70\n"

    _run_grade(engine, monkeypatch, ["1", "4"])    # run again: loads from the file
    assert "Dara: ពិន្ទុ [95, 71]" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["/solution_bank", "/solution bank account system"])
def test_solution_bank_shows_code(engine, command):
    result = engine.get_response(command)
    assert result.startswith("🏦 Bank Account System: កូដគំរូ")
    assert "class BankAccount:" in result and "self.__balance = 0" in result


def test_solution_bank_runs(engine, monkeypatch, capsys):
    answers = iter([
        "1", "Dara",
        "1", "Dara",                               # same name: not created
        "2", "Dara", "100",
        "3", "Dara", "150",                        # more than the balance
        "3", "Dara", "30.5",
        "2", "Dara", "-5",
        "2", "Nobody",
        "4", "Dara",
        "9", "5"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    exec(engine.lessons["/solutions"]["bank"]["code"], {})
    out = capsys.readouterr().out
    assert "គណនីនេះមានរួចហើយ" in out
    assert "សមតុល្យមិនគ្រប់គ្រាន់ (មានតែ $100.00)" in out
    assert "ចំនួនប្រាក់ត្រូវធំជាង 0" in out
    assert "រកមិនឃើញគណនីនេះទេ" in out
    assert "🏦 Dara: សមតុល្យ $69.50" in out
    assert "1. ដាក់ប្រាក់ +$100.00" in out and "2. ដកប្រាក់ -$30.50" in out
    assert "សូមជ្រើសរើសពី 1 ដល់ 5" in out


def test_solution_bank_balance_is_private(engine):
    scope = {}
    code = engine.lessons["/solutions"]["bank"]["code"]
    exec(code.split("accounts = {}")[0], scope)    # only the class
    account = scope["BankAccount"]("Dara")
    with pytest.raises(AttributeError):
        account.__balance
    assert account.get_balance() == 0


@pytest.mark.parametrize("command", ["/solution_library", "/solution library management"])
def test_solution_library_shows_code(engine, command):
    result = engine.get_response(command)
    assert result.startswith("📚 Library Management: កូដគំរូ")
    assert "class Book(Item):" in result and "super().__init__(title)" in result


def _run_library(engine, monkeypatch, answers):
    answers = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    exec(engine.lessons["/solutions"]["library"]["code"], {})


def test_solution_library_runs_and_saves(engine, monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)                    # library.txt goes in a temp folder
    _run_library(engine, monkeypatch, [
        "1",
        "2", "Python Basics", "Dara",
        "2", "Clean Code", "Bob",
        "2", "", "Nobody",                         # no title: not added
        "5",
        "3", "1", "Sokha",
        "3", "1", "Vanna",                         # already borrowed
        "4", "2",                                  # not borrowed yet
        "3", "9",                                  # no book 9
        "5", "9", "6"])
    out = capsys.readouterr().out
    assert "មិនទាន់មានសៀវភៅទេ" in out
    assert "សូមបញ្ចូលទាំងចំណងជើង" in out
    assert "គ្មានសៀវភៅណាកំពុងត្រូវគេខ្ចីទេ" in out
    assert "✅ Sokha បានខ្ចី Python Basics" in out
    assert "❌ Python Basics កំពុងត្រូវ Sokha ខ្ចី" in out
    assert "Clean Code មិនទាន់មានគេខ្ចីទេ" in out
    assert "លេខនេះមិនមានទេ" in out
    assert "📖 Python Basics 🔴 Sokha កំពុងខ្ចី (ដោយ Dara)" in out
    assert "សូមជ្រើសរើសពី 1 ដល់ 6" in out
    assert (tmp_path / "library.txt").read_text(encoding="utf-8") == \
        "Python Basics,Dara,Sokha\nClean Code,Bob,\n"

    _run_library(engine, monkeypatch, ["4", "1", "1", "6"])   # loads from the file
    out = capsys.readouterr().out
    assert "✅ Sokha បានសង Python Basics" in out
    assert "📖 Python Basics 🟢 នៅទំនេរ (ដោយ Dara)" in out


@pytest.mark.parametrize("command", ["/solution", "/solutions", "/solution_"])
def test_solution_list(engine, command):
    result = engine.get_response(command)
    assert "📂 កូដគំរូនៃ Final Projects" in result
    assert "🧮 Simple Calculator: /solution_calculator" in result
    assert "2. 🎯 Guess the Number: /solution_guess" in result
    assert "3. 🌡️ Temperature Converter: /solution_temperature" in result
    assert "4. ✅ To-Do List: /solution_todo" in result
    assert "5. 📒 Contact Book: /solution_contact" in result
    assert "6. 🧠 Quiz Game: /solution_quiz" in result
    assert "7. 🎓 Student Grade Manager: /solution_grade" in result
    assert "8. 🏦 Bank Account System: /solution_bank" in result
    assert "9. 📚 Library Management: /solution_library" in result
    assert "```" not in result


def test_solution_unknown_name(engine):
    result = engine.get_response("/solution_rocket")
    assert result.startswith('🤔 រកមិនឃើញកូដគំរូ "rocket"')
    assert "/solution_calculator" in result


def test_solution_not_counted_as_lesson(engine):
    engine.get_response("/solution_calculator")
    assert engine.progress == set()


def test_final_projects_points_to_solutions(engine):
    assert "/solution_calculator" in engine.get_response("/projects")


def test_every_final_project_has_a_solution(engine):
    """All 9 projects in /projects have sample code, in the same order."""
    titles = [e["title"] for e in engine.lessons["/solutions"].values()]
    assert len(titles) == 9
    projects = engine.get_response("/projects")
    positions = [projects.index(title) for title in titles]
    assert positions == sorted(positions)


def test_sidebar_final_projects_button_under_oop():
    pytest.importorskip("PyQt5")
    from ui.sidebar import TOPICS, PROJECTS_KEY
    keys = [k for k, _ in TOPICS]
    assert keys[-2:] == ["oop", PROJECTS_KEY]


# ── Damaged save files must never stop the app from starting ──────────
@pytest.mark.parametrize("text", [
    "[1]", "null", "5", "{", "", '{"completed": null}', '{"completed": 3}',
    '{"completed": [["x"], {}, null]}',
])
def test_damaged_progress_file_starts_empty(tmp_path, text):
    path = tmp_path / "p.json"
    path.write_text(text, encoding="utf-8")
    e = LessonEngine(progress_path=path, quiz_history_path=tmp_path / "q.json")
    assert e.progress == set()
    assert "0/11" in e.get_response("/progress")


@pytest.mark.parametrize("text", [
    "[]", "null", "{", '{"attempts": null}', '{"attempts": [5, null]}',
    '{"attempts": [{"topic": "loop"}]}',
    '{"attempts": [{"topic": ["loop"], "score": 1, "total": 3, "timestamp": "x"}]}',
    '{"attempts": [{"topic": "loop", "score": "a", "total": 3, "timestamp": "x"}]}',
    '{"attempts": [{"topic": "loop", "score": 1, "total": 3}]}',
])
def test_damaged_quiz_history_is_skipped(tmp_path, text):
    path = tmp_path / "q.json"
    path.write_text(text, encoding="utf-8")
    e = LessonEngine(progress_path=tmp_path / "p.json", quiz_history_path=path)
    assert e.quiz_history == []
    assert "0/11" in e.get_response("/progress")
    assert e.build_report_html()
    assert e.export_report(str(tmp_path / "r.csv"))


def test_good_quiz_records_survive_a_damaged_one(tmp_path):
    path = tmp_path / "q.json"
    path.write_text('{"attempts": [{"topic": "loop"}, {"topic": "loop", "score": 2, '
                    '"total": 10, "timestamp": "2026-12-01 10:00:00"}]}', encoding="utf-8")
    e = LessonEngine(progress_path=tmp_path / "p.json", quiz_history_path=path)
    assert [a["score"] for a in e.quiz_history] == [2]


# ── Final Projects that save to a file must be able to read it again ──
@pytest.mark.parametrize("key, typed", [
    ("contact", "2\nDara, Jr\n012\n2\nDara\n0,1\n2\nDara\n012\n4\nDara\n9,9\n6\n"),
    ("grade", "2\nDara, Jr\n2\nDara\n90\n4\n"),
    ("library", "2\nA, B\nC\n2\nBook\nX\n3\n1\nDara, Jr\n6\n"),
])
def test_sample_projects_restart_after_a_comma_is_typed(tmp_path, key, typed):
    import os
    import subprocess
    import sys
    code = LessonEngine().lessons["/solutions"][key]["code"]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    for keys in (typed, "1\n" + typed.strip().split("\n")[-1] + "\n"):   # then start again
        run = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, input=keys,
                             capture_output=True, text=True, encoding="utf-8",
                             env=env, timeout=20)
        assert run.returncode == 0, run.stderr
    assert "Dara" in run.stdout or "Book" in run.stdout


def test_version_matches_latest_release_in_changelog():
    import re
    from pathlib import Path
    from LessonCodePython.version import __version__
    text = (Path(__file__).resolve().parent.parent / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(r"^## \[(\d+\.\d+\.\d+)\]", text, re.MULTILINE).group(1) == __version__


# ── Lessons by number, and extra keywords ─────────────────────────────
def _new_engine(tmp_path):
    return LessonEngine(progress_path=tmp_path / "p.json", quiz_history_path=tmp_path / "q.json")


@pytest.mark.parametrize("text, topic", [
    ("1", "basic"), ("5", "loop"), ("11", "oop"), ("៥", "loop"),
    ("lesson 5", "loop"), ("/lesson 5", "loop"), ("មេរៀនទី ៥", "loop"), ("មេរៀន 5", "loop"),
    ("string", "variables"), ("how to use input", "variables"), ("អថេរ", "variables"),
    ("import", "function"), ("print", "basic"), ("រង្វិលជុំ", "loop"), ("ថ្នាក់", "oop"),
    ("loop through a string", "loop"), ("print a list", "array"),   # unchanged
])
def test_number_and_extra_keywords_open_the_lesson(tmp_path, text, topic):
    e = _new_engine(tmp_path)
    e.get_response(text)
    assert e.progress == {topic}


@pytest.mark.parametrize("text", ["0", "12", "99", "hello", "5 apples"])
def test_other_numbers_and_words_open_nothing(tmp_path, text):
    e = _new_engine(tmp_path)
    e.get_response(text)
    assert e.progress == set()


def test_number_after_quiz_list_starts_that_quiz(tmp_path):
    e = _new_engine(tmp_path)
    e.get_response("/quiz")
    assert "Quiz: 🔁 Loop" in e.get_response("5")
    assert e.is_quiz_active() and e.progress == set()
    e.get_response("/stop")
    e.get_response("5")
    assert not e.is_quiz_active() and e.progress == {"loop"}


# ── Quiz questions come in a new order every time ─────────────────────
@pytest.mark.shuffled
def test_quiz_order_changes_but_questions_stay_the_same(tmp_path):
    e = _new_engine(tmp_path)
    original = [q["question"] for q in e.quizzes["loop"]]
    orders = set()
    for _ in range(20):
        e.get_response("/quiz loop")
        asked = [q["question"] for q in e._quiz_state["questions"]]
        assert sorted(asked) == sorted(original)      # none missing or repeated
        orders.add(tuple(asked))
        e.get_response("/stop")
    assert len(orders) > 1
    assert [q["question"] for q in e.quizzes["loop"]] == original


@pytest.mark.shuffled
def test_shuffled_quiz_is_still_scored_correctly(tmp_path):
    e = _new_engine(tmp_path)
    e.get_response("/quiz oop")
    assert "10/10" in _answer_all(e, correct=True)


# ── End of a quiz: review of the wrong answers ────────────────────────
def test_quiz_end_lists_only_the_wrong_answers(tmp_path):
    e = _new_engine(tmp_path)
    e.get_response("/quiz loop")
    for i, q in enumerate(e.quizzes["loop"]):
        pick = q["answer"] if i != 2 else (q["answer"] + 1) % 4     # only Q3 wrong
        result = e.get_response("ABCD"[pick])
    q = e.quizzes["loop"][2]
    review = result.split("📌")[1]
    assert "9/10" in result and "(1)" in review
    assert f"3. {q['question']}" in review
    assert f"អ្នកឆ្លើយ: {q['options'][(q['answer'] + 1) % 4]}" in review
    assert f"ត្រូវជា: {q['options'][q['answer']]}" in review
    assert review.count("❌") == 1
    assert "/quiz 5" in review


def test_perfect_quiz_has_no_review(tmp_path):
    e = _new_engine(tmp_path)
    e.get_response("/quiz loop")
    result = _answer_all(e, correct=True)
    assert "📌" not in result and "ត្រូវទាំងអស់" in result


# ── Answer buttons ────────────────────────────────────────────────────
def test_answer_letters_follow_the_quiz(tmp_path):
    e = _new_engine(tmp_path)
    assert e.answer_letters() == []
    e.get_response("/quiz loop")
    assert e.answer_letters() == ["A", "B", "C", "D"]
    saved = e.cancel_quiz()
    assert e.answer_letters() == []
    e.restore_quiz(saved)
    _answer_all(e, correct=True)
    assert e.answer_letters() == []


# ── Sample code: letters typed where a number is needed ───────────────
@pytest.mark.parametrize("key, answers, expected", [
    ("calculator", ["abc", "8", "+", "", "2", "n"], "លទ្ធផល: 10.0"),
    ("guess", ["abc", "", "42"], "អ្នកទាយ 1 ដង"),
    ("temperature", ["1", "hot", "100", "2", "x", "32", "3"], "32.0°F = 0.0°C"),
    ("todo", ["2", "Homework", "3", "one", "3", "1", "4"], "បានលុប: Homework"),
    ("grade", ["2", "Dara", "A", "90", "1", "4"], "Dara: ពិន្ទុ [90]"),
    ("bank", ["1", "Dara", "2", "Dara", "ten", "10", "3", "Dara", "x", "4", "4", "Dara", "5"],
     "សមតុល្យ $6.00"),
    ("library", ["2", "Book", "Bob", "3", "one", "3", "1", "Dara", "6"], "Dara បានខ្ចី Book"),
])
def test_sample_code_survives_letters_instead_of_numbers(
        engine, monkeypatch, capsys, tmp_path, key, answers, expected):
    import random
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(random, "randint", lambda a, b: 42)
    typed = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(typed))
    exec(engine.lessons["/solutions"][key]["code"], {})
    out = capsys.readouterr().out
    assert "សូមបញ្ចូលជាលេខ" in out
    assert expected in out
    assert next(typed, None) is None        # every answer was used

"""Tests for iamai.stroke_template_detector.

Covers: strip_numbers, extract_skeletons, detect_template_loop,
_classify_severity, _compute_confidence, template_report, template_summary,
TemplateLoopReport properties, edge cases.
"""

import pytest

from iamai.stroke_template_detector import (
    DEFAULT_LOOP_RATIO,
    DEFAULT_MIN_REPEAT,
    DEFAULT_WINDOW,
    MIN_BODY_WORDS,
    TemplateLoopReport,
    _classify_severity,
    _compute_confidence,
    detect_template_loop,
    extract_skeletons,
    strip_numbers,
    template_report,
    template_summary,
)


# ── strip_numbers() ─────────────────────────────────────────────────────


class TestStripNumbers:
    def test_basic(self):
        assert strip_numbers("7625 strokes written so far into 2788 files") == \
            "strokes written so far into files"

    def test_no_digits(self):
        assert strip_numbers("hello world") == "hello world"

    def test_all_digits(self):
        assert strip_numbers("123 456") == ""

    def test_empty_string(self):
        assert strip_numbers("") == ""

    def test_leading_trailing_digits(self):
        assert strip_numbers("42 commits deep 7") == "commits deep"

    def test_mixed_whitespace(self):
        result = strip_numbers("tree is  2788  files ; 732205  lines")
        assert result == "tree is files ; lines"

    def test_embedded_digits(self):
        assert strip_numbers("commit 1544: the count") == "commit : the count"

    def test_single_word_with_digits(self):
        assert strip_numbers("abc123def") == "abcdef"


# ── extract_skeletons() ─────────────────────────────────────────────────


class TestExtractSkeletons:
    def test_basic(self):
        strokes = [
            {"text": "7625 strokes written so far into 2788 files"},
            {"text": "tree is 2788 files; 732205 lines is a lot"},
        ]
        sk = extract_skeletons(strokes)
        assert len(sk) == 2
        assert "strokes written so far into files" in sk[0]

    def test_short_strokes_skipped(self):
        strokes = [
            {"text": "note"},
            {"text": "hi"},
            {"text": "7625 strokes written so far into 2788 files"},
        ]
        sk = extract_skeletons(strokes, min_words=MIN_BODY_WORDS)
        assert len(sk) == 1

    def test_custom_body_key(self):
        strokes = [{"body": "hello world this is a test"}]
        sk = extract_skeletons(strokes, body_key="body")
        assert len(sk) == 1

    def test_empty_input(self):
        assert extract_skeletons([]) == []

    def test_missing_key(self):
        strokes = [{"wrong_key": "some text that is long enough"}]
        sk = extract_skeletons(strokes, body_key="text")
        # missing key returns "" which is below min_words → skipped
        assert sk == []

    def test_all_too_short(self):
        strokes = [{"text": "a"}, {"text": "b"}, {"text": "c"}]
        assert extract_skeletons(strokes) == []


# ── detect_template_loop() ──────────────────────────────────────────────


class TestDetectTemplateLoop:
    def _make_loop(self, templates, cycles=10):
        """Build a skeleton list that cycles through templates."""
        return list(templates * cycles)

    def test_no_loop_empty(self):
        report = detect_template_loop([])
        assert not report.has_loop
        assert report.severity == "none"

    def test_clear_loop_detected(self):
        templates = (
            "strokes written so far into files",
            "tree is files ; lines is a lot for a toy",
            "the count of times this repo was pushed not the work done",
            "python files logged thoughts",
            "lines across tracked files commits deep",
        )
        skeletons = self._make_loop(templates, cycles=15)
        report = detect_template_loop(skeletons, window=60, min_repeat=3)
        assert report.has_loop
        assert report.severity in ("moderate", "severe")
        assert report.confidence > 0.5

    def test_no_loop_all_unique(self):
        skeletons = [f"unique sentence number {i} with different words" for i in range(60)]
        report = detect_template_loop(skeletons, window=60)
        assert not report.has_loop
        assert report.severity == "none"

    def test_mild_loop(self):
        # Only 60% of the window loops — right at the threshold
        looping = ["template A sentence here always"] * 20
        unique = [f"totally different sentence {i} about various things" for i in range(14)]
        skeletons = looping + unique
        report = detect_template_loop(
            skeletons, window=len(skeletons), min_repeat=3, loop_ratio=0.60,
        )
        # 20/34 ≈ 0.588 — below threshold
        assert not report.has_loop

    def test_window_truncation(self):
        """Only the last `window` items should be examined."""
        old_loop = ["old template sentence here"] * 100
        new_unique = [f"brand new sentence {i} about different things" for i in range(60)]
        skeletons = old_loop + new_unique
        report = detect_template_loop(skeletons, window=60, min_repeat=3)
        assert not report.has_loop

    def test_min_repeat_threshold(self):
        """Skeletons appearing fewer than min_repeat times should not count."""
        skeletons = [
            "template A here", "template A here",  # only 2 occurrences
        ] + [f"unique {i} different words in this sentence" for i in range(58)]
        report = detect_template_loop(skeletons, window=60, min_repeat=5)
        assert not report.has_loop

    def test_severity_severe(self):
        templates = (
            "strokes written so far into files",
            "tree is files lines is a lot",
        )
        skeletons = self._make_loop(templates, cycles=50)
        report = detect_template_loop(skeletons, window=60, min_repeat=3)
        assert report.severity == "severe"

    def test_severity_moderate(self):
        # Mix: 80% loop
        looping = ["template sentence here always"] * 48
        unique = [f"unique sentence {i} with different words" for i in range(12)]
        skeletons = looping + unique
        report = detect_template_loop(
            skeletons, window=60, min_repeat=3, loop_ratio=0.60,
        )
        if report.has_loop:
            assert report.severity == "moderate"

    def test_looping_skeletons_reported(self):
        templates = (
            "alpha template sentence",
            "beta template sentence",
            "gamma template sentence",
        )
        skeletons = self._make_loop(templates, cycles=25)
        report = detect_template_loop(skeletons, window=60, min_repeat=3)
        assert len(report.looping_skeletons) == 3

    def test_total_strokes_count(self):
        skeletons = ["a b c d e f g"] * 30
        report = detect_template_loop(skeletons, window=20)
        assert report.total_strokes == 20

    def test_unique_skeletons_count(self):
        skeletons = ["aaa", "bbb", "aaa", "bbb"] * 15
        report = detect_template_loop(skeletons, window=30)
        assert report.unique_skeletons == 2


# ── _classify_severity() ────────────────────────────────────────────────


class TestClassifySeverity:
    def test_no_loop(self):
        assert _classify_severity(0.5, False) == "none"

    def test_severe(self):
        assert _classify_severity(0.95, True) == "severe"

    def test_moderate(self):
        assert _classify_severity(0.80, True) == "moderate"

    def test_mild(self):
        assert _classify_severity(0.65, True) == "mild"

    def test_boundary_090(self):
        assert _classify_severity(0.90, True) == "severe"

    def test_boundary_075(self):
        assert _classify_severity(0.75, True) == "moderate"


# ── _compute_confidence() ───────────────────────────────────────────────


class TestComputeConfidence:
    def test_empty(self):
        assert _compute_confidence(0.0, 0, (), 0) == 0.0

    def test_too_few_samples(self):
        assert _compute_confidence(0.5, 1, ("a",), 3) == 0.0

    def test_high_confidence(self):
        conf = _compute_confidence(0.95, 3, ("a", "b", "c"), 60)
        assert conf > 0.7

    def test_low_confidence_many_unique(self):
        conf = _compute_confidence(0.65, 50, ("a",), 60)
        assert conf < 0.6

    def test_returns_float(self):
        result = _compute_confidence(0.7, 5, ("a", "b"), 30)
        assert isinstance(result, float)


# ── template_report() ───────────────────────────────────────────────────


class TestTemplateReport:
    def test_basic_flow(self):
        strokes = [
            {"text": f"{i*100} strokes written so far into {i*50} files"}
            for i in range(1, 61)
        ]
        report = template_report(strokes, window=60)
        assert isinstance(report, TemplateLoopReport)
        # All strokes share the same skeleton → should detect loop
        assert report.has_loop

    def test_empty(self):
        report = template_report([], window=10)
        assert not report.has_loop


# ── template_summary() ──────────────────────────────────────────────────


class TestTemplateSummary:
    def test_no_loop_message(self):
        report = TemplateLoopReport(
            has_loop=False,
            severity="none",
            loop_ratio=0.0,
            unique_skeletons=10,
            looping_skeletons=(),
            total_strokes=20,
            confidence=0.0,
        )
        msg = template_summary(report)
        assert "no template loop" in msg

    def test_loop_message(self):
        report = TemplateLoopReport(
            has_loop=True,
            severity="severe",
            loop_ratio=0.95,
            unique_skeletons=3,
            looping_skeletons=("a", "b", "c"),
            total_strokes=60,
            confidence=0.88,
        )
        msg = template_summary(report)
        assert "severe" in msg
        assert "3 cycling" in msg
        assert "95%" in msg


# ── TemplateLoopReport dataclass ─────────────────────────────────────────


class TestTemplateLoopReport:
    def test_verdict_property(self):
        report = TemplateLoopReport(
            has_loop=True,
            severity="moderate",
            loop_ratio=0.75,
            unique_skeletons=5,
            looping_skeletons=("a",),
            total_strokes=40,
            confidence=0.7,
        )
        assert report.verdict == "moderate"

    def test_frozen(self):
        report = TemplateLoopReport(
            has_loop=False,
            severity="none",
            loop_ratio=0.0,
            unique_skeletons=0,
            looping_skeletons=(),
            total_strokes=0,
            confidence=0.0,
        )
        with pytest.raises(AttributeError):
            report.severity = "severe"


# ── integration: realistic data ─────────────────────────────────────────


class TestRealisticData:
    """Simulate the actual nine-module loop pattern from history.md."""

    TEMPLATES = [
        "a repo that only accumulates is a landfill with a README. At this moment: {} python files, {} logged thoughts.",
        "commit history is the only honest documentation because it cannot be backdated. At this moment: tree is {} files; {} lines is a lot for a toy.",
        "most architecture is choosing which coupling you will live with. At this moment: commit {}: the count of times this repo was pushed, not the work done.",
        "automation fails quietly, so the log has to say something even when nothing happened. At this moment: {} strokes written so far into {} files.",
        "naming is hard because a bad name is cheap to type and expensive to keep. At this moment: {} lines across {} tracked files, {} commits deep.",
    ]

    def test_detects_nine_module_loop(self):
        strokes = []
        for i in range(60):
            tmpl = self.TEMPLATES[i % len(self.TEMPLATES)]
            # Fill in fake numbers
            n_args = tmpl.count("{}")
            text = tmpl.format(*[str(1000 + i * 10 + j) for j in range(n_args)])
            strokes.append({"text": text})

        report = template_report(strokes, window=60)
        assert report.has_loop
        assert report.severity in ("moderate", "severe")
        assert report.confidence > 0.5
        assert report.unique_skeletons == 5

    def test_broken_loop_not_detected(self):
        """If the loop is broken by genuinely varied content, should not flag."""
        strokes = []
        for i in range(15):
            tmpl = self.TEMPLATES[i % len(self.TEMPLATES)]
            n_args = tmpl.count("{}")
            text = tmpl.format(*[str(1000 + i * 10 + j) for j in range(n_args)])
            strokes.append({"text": text})
        # Now add 45 genuinely unique strokes — every sentence is
        # structurally different so no skeleton repeats enough to loop
        unique_sentences = [
            "the writer noticed that entropy was increasing in the latest commit batch",
            "reviewing the devlog today revealed three patterns worth documenting for future visits",
            "every stroke should contribute something the tree has not seen before this morning",
            "the gap between automation and intelligence is knowing when to stop repeating old patterns",
            "after checking the monitor dashboard it became clear that progress was real and measurable",
            "push divergence can signal either a genuine conflict or a harmless race condition between writers",
            "the caretaker checklist has grown organically over hundreds of visits without becoming unwieldy",
            "stale lock files are the most common cause of silent batch committer failures in this repository",
            "freshness scores hover in the varied zone when templates share enough words to fool trigram matching",
            "a good restart strategy begins with knowing exactly which processes died and in what order",
            "the commit history tells a story that no README could capture because it was written in real time",
            "process death detection latency is the silent killer of long-running autonomous writing systems",
            "every ten minutes the batch committer wakes up and checks whether anything needs committing today",
            "the writer loop runs at fifteen second intervals which is fast enough to stay fresh but slow enough to think",
            "ssh key permissions on FUSE filesystems are a recurring pain point that no amount of documentation has solved",
            "a repository that only accumulates files without pruning is eventually a landfill with a README",
            "commit breadth measures how many different files a single commit touches which reveals refactoring patterns",
            "the heartbeat module tracks writer liveness with a simple timestamp that caretakers can check remotely",
            "restart settling detection measures how quickly the writer returns to normal cadence after a crash",
            "stroke diversity analyzers help caretakers spot when the writer has fallen into a content loop",
            "the push gate checks remote sync status before allowing a push to prevent divergence accidents",
            "backlog drain rate tells us whether the committer is keeping up with the writer or falling behind",
            "template cycling is a subtle form of content recycling that fools both novelty and loop detectors",
            "the caretaker visit counter has passed eight hundred and thirty seven which is a lot of supervision",
            "session continuity scoring helps quantify whether each restart picks up where the last one left off",
            "a well-designed deadman switch can catch process death faster than any polling interval allows",
            "the stroke pacer adjusts writing speed based on recent output to maintain even cadence throughout the day",
            "commit message quality matters because future caretakers read git log to understand what happened and why",
            "the merge conflict scanner checks for unresolved conflicts before every push attempt to prevent rejection",
            "process graveyard entries track how many times each component has been resurrected across all visits",
            "the content loop detector found periodic kind sequences but missed the template rotation in note bodies",
            "stroke coherence measures whether consecutive thoughts from the same category maintain topical consistency",
            "the rebase rescue tool automatically pulls and rebases when a push fails due to remote changes",
            "deploy key lifecycle monitoring catches expiring ssh keys before they cause push failures at night",
            "the push debt calculator estimates how many commits are waiting to reach the remote repository safely",
            "stale stash entries accumulate silently and can cause merge conflicts weeks after they were created",
            "the writer vocabulary entropy module tracks whether the writing is becoming more or less diverse over time",
            "commit freshness indicators help distinguish genuine progress from mechanical file modifications",
            "the caretaker overhead ratio measures how much of each visit is spent on process maintenance versus content",
            "push readiness probes verify that the ssh connection works before attempting a real push operation",
            "the stroke gap alert fires when the writer has been silent longer than twice its expected cadence",
            "tree age analysis shows which files have not been touched recently and might be candidates for pruning",
            "the zombie detector catches processes that appear alive in the process table but produce no output",
            "visit interval monitoring tracks how regularly caretakers check in and whether gaps are growing",
            "the unpushed age metric tells us how long local commits have been waiting for a successful push",
        ]
        strokes.extend([{"text": s} for s in unique_sentences])

        report = template_report(strokes, window=60)
        # Only 15/60 = 25% match looping templates
        assert report.loop_ratio < 0.5

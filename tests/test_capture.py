import os
import tempfile
import threading
import time
import unittest

import capture
from capture import (
    Start,
    TextCapturer,
    _anchor_consistent,
    _anchor_near_start,
    _find_anchor,
    _has_content,
    _is_strong_anchor,
    _smallest_containing,
    _tiling_slots,
    _trim_to_anchor,
    _trim_trailing_ui,
)


class _BlockingCapturer(TextCapturer):
    def __init__(self, on_text, on_error):
        super().__init__(on_text, on_error, debug=False)
        self.started = threading.Event()
        self.release = threading.Event()

    def _extract(self, x, y, log):
        if x == 1:
            self.started.set()
            self.release.wait(2)
        return "最初の結果" if x == 1 else "最後の結果"


class CaptureGenerationTests(unittest.TestCase):
    def test_cancel_discards_an_inflight_result(self):
        spoken = []
        errors = []
        capturer = _BlockingCapturer(spoken.append, lambda: errors.append(True))
        capturer.start()

        capturer.request(1, 1)
        self.assertTrue(capturer.started.wait(1))
        capturer.cancel()
        capturer.release.set()
        time.sleep(0.1)

        self.assertEqual([], spoken)
        self.assertEqual([], errors)

    def test_a_new_click_discards_the_previous_result(self):
        spoken = []
        delivered = threading.Event()

        def on_text(text):
            spoken.append(text)
            delivered.set()

        capturer = _BlockingCapturer(on_text, self.fail)
        capturer.start()

        capturer.request(1, 1)
        self.assertTrue(capturer.started.wait(1))
        capturer.request(2, 2)
        capturer.release.set()
        self.assertTrue(delivered.wait(1))

        self.assertEqual(["最後の結果"], spoken)


class CaptureValidationTests(unittest.TestCase):
    def test_anchor_must_correspond_to_the_start_of_the_result(self):
        anchor = "平素より当社サービスをご利用いただき、ありがとうございます。"
        self.assertTrue(_anchor_near_start(anchor + "\n本文", anchor))
        self.assertTrue(_anchor_near_start("当社サービスをご利用いただき、本文", anchor))
        self.assertFalse(_anchor_near_start("候補が更新されました", anchor))

    def test_anchor_matching_ignores_whitespace(self):
        self.assertEqual(2, _find_anchor("前\n契 約 本文", "契約本文"))

    def test_short_or_symbol_only_names_are_not_strong_anchors(self):
        self.assertFalse(_is_strong_anchor("OK"))
        self.assertFalse(_is_strong_anchor("1234"))
        self.assertTrue(_is_strong_anchor("読み上げ対象"))

    def test_trailing_ui_counters_are_removed(self):
        self.assertEqual("本文です", _trim_trailing_ui("本文です\n12\n3.5万\n\ufffc"))

    def test_trailing_reaction_labels_are_removed(self):
        text = ("本文です。\n\ufffc\n返信\n24\n件\n"
                "共感した\n4174\nなるほど\n227\nうーん")
        self.assertEqual("本文です。", _trim_trailing_ui(text))

    def test_short_closing_lines_of_the_body_are_kept(self):
        # 件数だけの行が伴わない短い行は本文の一部として残す
        self.assertEqual("本文です。\nおわり", _trim_trailing_ui("本文です。\nおわり"))
        self.assertEqual("ではまた\n了解\nはい",
                         _trim_trailing_ui("ではまた\n了解\nはい"))


class AnchorConsistencyTests(unittest.TestCase):
    ELEMENT = "クリックした段落の本文がここに入ります。"
    BODY = "前置きの段落。\n" + ELEMENT + "\n後続の段落。"
    BASE = BODY.index(ELEMENT)

    def test_a_position_inside_the_clicked_element_is_accepted(self):
        idx = self.BODY.index("ここに入ります")
        self.assertTrue(_anchor_consistent(idx, self.BASE, self.ELEMENT))

    def test_a_position_outside_the_clicked_element_is_rejected(self):
        idx = self.BODY.index("後続の段落")
        self.assertFalse(_anchor_consistent(idx, self.BASE, self.ELEMENT))

    def test_it_passes_when_the_element_text_cannot_be_verified(self):
        # 要素テキストが弱い / 本文中に見つからない (-1) ときは検証できないので通す
        self.assertTrue(_anchor_consistent(0, 0, "OK"))
        self.assertTrue(_anchor_consistent(0, -1, self.ELEMENT))


class _FakeRect:
    def __init__(self, left, top, right, bottom):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom


class _FakeRange:
    """等幅・折り返しありのテキストを模した TextRange。

    文字 i は line = i // LINE_LEN 行目の col = i % LINE_LEN 列目にあり、
    矩形は (col*W, line*H)-((col+1)*W, (line+1)*H)。UI Automation を起動せずに
    「矩形だけでクリック位置の文字を割り出す」ロジックを検証するために使う。
    """

    LINE_LEN = 10
    W = 8
    H = 20

    def __init__(self, text, start=0, end=None):
        self.text = text
        self.start = start
        self.end = len(text) if end is None else end

    def Clone(self):
        return _FakeRange(self.text, self.start, self.end)

    def GetText(self, limit=-1):
        chunk = self.text[self.start:self.end]
        return chunk if limit < 0 else chunk[:limit]

    def MoveEndpointByUnit(self, endpoint, unit, count, waitTime=0):
        if endpoint == Start:
            target = max(0, min(len(self.text), self.start + count))
            moved = target - self.start
            self.start = target
            self.end = max(self.end, self.start)
        else:
            target = max(self.start, min(len(self.text), self.end + count))
            moved = target - self.end
            self.end = target
        return moved

    def MoveEndpointByRange(self, endpoint, other, other_endpoint, waitTime=0):
        # End を自身の Start へ畳む / 文書末尾まで伸ばす用途に使う
        self.end = other.start if other_endpoint == Start else other.end
        return True

    def GetBoundingRectangles(self):
        rects = []
        for i in range(self.start, self.end):
            line, col = divmod(i, self.LINE_LEN)
            rects.append(_FakeRect(col * self.W, line * self.H,
                                   (col + 1) * self.W, (line + 1) * self.H))
        return rects


class ClickCharacterTests(unittest.TestCase):
    """クリックした「文字」から読み始められるか(行頭からではなく)。"""

    TEXT = "0123456789" * 5  # 5 行 x 10 文字

    def setUp(self):
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)

    def _refine(self, x, y):
        return self.capturer._refine_to_click_char(_FakeRange(self.TEXT), x, y)

    def test_reading_starts_at_the_clicked_character(self):
        # 3 行目 (y=40..60) の 5 文字目 (x=32..40) をクリック
        self.assertEqual("456789" + self.TEXT[30:], self._refine(35, 50).GetText())

    def test_clicking_the_left_margin_starts_at_the_head_of_that_line(self):
        self.assertEqual(self.TEXT[20:], self._refine(0, 50).GetText())

    def test_clicking_the_first_character_keeps_the_whole_range(self):
        self.assertEqual(self.TEXT, self._refine(0, 10).GetText())

    def test_a_click_below_every_character_leaves_the_range_untouched(self):
        self.assertEqual(self.TEXT, self._refine(35, 5000).GetText())


class _DegenerateRectRange(_FakeRange):
    """リンク先頭など、Chromium が高さ 0 の退化矩形 (0,0,1,0) を返す文字を再現する。"""

    BROKEN = {3, 4}

    def Clone(self):
        return _DegenerateRectRange(self.text, self.start, self.end)

    def GetBoundingRectangles(self):
        rects = super().GetBoundingRectangles()
        for n, i in enumerate(range(self.start, self.end)):
            if i in self.BROKEN:
                rects[n] = _FakeRect(0, 0, 1, 0)
        return rects


class DegenerateRectTests(unittest.TestCase):
    TEXT = "0123456789" * 5

    def setUp(self):
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)

    def _refine(self, x, y):
        return self.capturer._refine_to_click_char(
            _DegenerateRectRange(self.TEXT), x, y)

    def test_rects_with_zero_height_are_dropped(self):
        self.assertEqual([], capture._rects(_DegenerateRectRange(self.TEXT, 3, 5)))

    def test_a_click_after_unmeasurable_characters_still_starts_at_the_clicked_one(self):
        # 1 行目 (y=0..20) の 7 文字目 (x=48..56)。3,4 文字目は矩形が取れない
        self.assertEqual(self.TEXT[6:], self._refine(52, 10).GetText())

    def test_an_unmeasurable_character_is_not_skipped_when_it_is_the_clicked_one(self):
        # 4 文字目自体は測れない。手前から読むだけで、それより後ろには進まない
        start = len(self.TEXT) - len(self._refine(30, 10).GetText())
        self.assertLessEqual(start, 4)


class _OddRectRange(_FakeRange):
    """指定した文字だけ、測れない矩形 / 幅 1px の退化矩形を返す。"""

    BROKEN = set()   # 高さ 0 の矩形 (測れない)
    NARROW = set()   # 左端だけの幅 1px の矩形 (実体が無い)

    def Clone(self):
        return type(self)(self.text, self.start, self.end)

    def GetBoundingRectangles(self):
        rects = super().GetBoundingRectangles()
        for n, i in enumerate(range(self.start, self.end)):
            if i in self.BROKEN:
                rects[n] = _FakeRect(0, 0, 1, 0)
            elif i in self.NARROW:
                rects[n].right = rects[n].left + 1
        return rects


class _BrokenFive(_OddRectRange):
    BROKEN = {5}


class _NarrowFive(_OddRectRange):
    NARROW = {5}


class _NarrowFirst(_OddRectRange):
    NARROW = {0}


class ClickAfterUnmeasurableCharTests(unittest.TestCase):
    """測れない文字の直後 / 退化矩形の文字をクリックしても、押した文字から始める。"""

    TEXT = "0123456789" * 5

    def setUp(self):
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)

    def _head(self, cls, x, y):
        return self.capturer._refine_to_click_char(cls(self.TEXT), x, y).GetText()

    def test_the_char_after_an_unmeasurable_one_is_where_reading_starts(self):
        # 5 文字目は測れない。6 文字目 (x=48..56) をクリックしたら 5 文字目に戻らない
        self.assertEqual(self.TEXT[6:], self._head(_BrokenFive, 52, 10))

    def test_the_left_edge_of_the_char_after_an_unmeasurable_one_counts(self):
        self.assertEqual(self.TEXT[6:], self._head(_BrokenFive, 48, 10))

    def test_a_click_before_the_char_after_an_unmeasurable_one_does_not_skip(self):
        # 4 文字目 (x=32..40) をクリック。測れない 5 文字目より先へ進まない
        self.assertEqual(self.TEXT[4:], self._head(_BrokenFive, 36, 10))

    def test_a_first_char_with_a_one_pixel_rect_is_not_dropped(self):
        # 行頭の文字 (x=0..8) の矩形が幅 1px (0..1) でも、その中央 (4) を押せば行頭から読む。
        # 以前は右端 1 <= 4 で「手前」と判定され、先頭 1 文字が欠けていた
        self.assertEqual(self.TEXT, self._head(_NarrowFirst, 4, 10))

    def test_a_one_pixel_rect_does_not_make_the_clicked_char_look_passed(self):
        # 5 文字目 (x=40..48) の矩形が幅 1px (40..41) でも、その中央 (44) を押せば 5 文字目から
        self.assertEqual(self.TEXT[5:], self._head(_NarrowFive, 44, 10))


class TrimToAnchorTests(unittest.TestCase):
    ANCHOR = "ABCDEFG hello world"

    def test_text_starting_before_the_clicked_element_is_cut_to_its_head(self):
        text = "い。\nユーザー名四 @user4\n" + self.ANCHOR + "、続き。"
        self.assertEqual(self.ANCHOR + "、続き。", _trim_to_anchor(text, self.ANCHOR))

    def test_text_that_already_starts_at_the_element_is_unchanged(self):
        text = self.ANCHOR + "、続き。"
        self.assertEqual(text, _trim_to_anchor(text, self.ANCHOR))

    def test_text_without_the_anchor_is_unchanged(self):
        self.assertEqual("別の文", _trim_to_anchor("別の文", self.ANCHOR))
        self.assertEqual("本文", _trim_to_anchor("本文", ""))


class _LineRange(_FakeRange):
    """行単位の移動ができ、MEASURED_LINES 行目以降は矩形が取れない TextRange。

    文書末尾の隠れた領域や line-clamp で見えない行を再現する。
    """

    MEASURED_LINES = 4

    def Clone(self):
        return _LineRange(self.text, self.start, self.end)

    def ExpandToEnclosingUnit(self, unit, waitTime=0):
        self.start = self.start // self.LINE_LEN * self.LINE_LEN
        self.end = min(len(self.text), self.start + self.LINE_LEN)

    def Move(self, unit, count, waitTime=0):
        lines = (len(self.text) + self.LINE_LEN - 1) // self.LINE_LEN
        cur = self.start // self.LINE_LEN
        target = max(0, min(lines - 1, cur + count))
        self.start = target * self.LINE_LEN
        self.end = min(len(self.text), self.start + self.LINE_LEN)
        return target - cur

    def GetBoundingRectangles(self):
        limit = self.MEASURED_LINES * self.LINE_LEN
        rects = super().GetBoundingRectangles()
        return [r for n, r in zip(range(self.start, self.end), rects) if n < limit]


class LineSeekIntoUnmeasurableRegionTests(unittest.TestCase):
    TEXT = "0123456789" * 6  # 6 行。4 行目 (添字 3) までは矩形が取れ、5 行目以降は取れない

    def setUp(self):
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)

    def test_the_click_line_is_found_even_when_the_jump_lands_in_unmeasurable_lines(self):
        # 倍々の探索が 4 行先 (測れない領域) へ飛んでも、手前の 3 行目 (y=60..80) の
        # クリック文字 (x=16..24 の 3 文字目) を見つける。以前は 2 行目の先頭から読んでいた
        seed = _LineRange(self.TEXT)
        seed.ExpandToEnclosingUnit(None)
        rng, verified = self.capturer._start_range_at_point(None, 20, 70, seed=seed)
        self.assertTrue(verified)
        self.assertEqual(self.TEXT[32:40], rng.GetText())


class _SpacedLineRange(_LineRange):
    """行と行のあいだに余白がある TextRange。行 n は y = n*PITCH .. n*PITCH+H。"""

    PITCH = 40
    MEASURED_LINES = 99

    def Clone(self):
        return type(self)(self.text, self.start, self.end)

    def GetBoundingRectangles(self):
        rects = []
        for i in range(self.start, self.end):
            line, col = divmod(i, self.LINE_LEN)
            rects.append(_FakeRect(col * self.W, line * self.PITCH,
                                   (col + 1) * self.W, line * self.PITCH + self.H))
        return rects


class _FarSpacedLineRange(_SpacedLineRange):
    PITCH = 120


class GapClickTests(unittest.TestCase):
    """行間や段落の余白を押したとき(Claude デスクトップの実測: 以前は取得失敗)。"""

    TEXT = "".join(c * 10 for c in "abcdef")   # 1 行に 1 種類の文字

    def setUp(self):
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)

    def _start(self, cls, start_line, y):
        seed = cls(self.TEXT, start_line * 10, start_line * 10 + 10)
        return self.capturer._start_range_at_point(None, 20, y, seed=seed)

    def test_a_click_just_below_a_line_reads_from_that_line(self):
        # 2 行目は y=40..60、3 行目は y=80..100。y=65 は 2 行目の 5px 下
        rng, verified = self._start(_SpacedLineRange, 0, 65)
        self.assertTrue(verified)
        self.assertEqual({"b"}, set(rng.GetText()))

    def test_a_click_just_above_the_first_line_reads_from_it(self):
        # 上に行が無い(段落の上の余白)。すぐ下の行から読む
        class Shifted(_SpacedLineRange):
            def GetBoundingRectangles(self):
                rects = super().GetBoundingRectangles()
                return [_FakeRect(r.left, r.top + 100, r.right, r.bottom + 100)
                        for r in rects]
        rng, verified = self._start(Shifted, 0, 96)
        self.assertTrue(verified)
        self.assertEqual({"a"}, set(rng.GetText()))

    def test_the_line_found_by_seeking_back_is_used_too(self):
        # 種が押した位置より下の行(5 行目)。戻って 2 行目の下の余白を見つける
        rng, verified = self._start(_SpacedLineRange, 4, 65)
        self.assertTrue(verified)
        self.assertEqual({"b"}, set(rng.GetText()))

    def test_a_click_far_from_every_line_is_still_unverified(self):
        # 行は y=0..20 と y=120..140。y=70 はどちらからも 32px より遠い
        _, verified = self._start(_FarSpacedLineRange, 0, 70)
        self.assertFalse(verified)


class _HiddenHeadRange(_LineRange):
    """先頭の HIDDEN_LINES 行がスクロールで欄の上へ隠れ、矩形が取れない TextRange。"""

    HIDDEN_LINES = 2
    MEASURED_LINES = 99

    def Clone(self):
        return _HiddenHeadRange(self.text, self.start, self.end)

    def CompareEndpoints(self, src, other, target):
        mine = self.start if src == Start else self.end
        theirs = other.start if target == Start else other.end
        return mine - theirs

    def GetBoundingRectangles(self):
        limit = self.HIDDEN_LINES * self.LINE_LEN
        rects = super().GetBoundingRectangles()
        return [r for n, r in zip(range(self.start, self.end), rects) if n >= limit]


class _MissingLineRects(_HiddenHeadRange):
    """本文の途中だけが見えており、Line で取得した範囲は測れない。"""
    MEASURED_LINES = 136

    def Clone(self):
        return _MissingLineRects(self.text, self.start, self.end)

    def ExpandToEnclosingUnit(self, unit, waitTime=0):
        super().ExpandToEnclosingUnit(unit, waitTime)
        self.expanded = True

    def GetBoundingRectangles(self):
        if getattr(self, "expanded", False):
            return []
        return super().GetBoundingRectangles()


class HiddenHeadLineTests(unittest.TestCase):
    """押した要素の先頭の行が隠れていても、押した行から読む(要素の先頭に戻らない)。"""

    TEXT = "0123456789" * 6

    def setUp(self):
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)

    def test_missing_line_rects_use_clicked_character(self):
        text = "あいうえおかきくけこ" * 136
        for i in (20, 31, 235, 999, 1359):
            with self.subTest(i=i):
                rng, verified = self.capturer._start_range_at_point(
                    None, i % 10 * 8 + 4, i // 10 * 20 + 10, seed=_MissingLineRects(text))
                self.assertTrue(verified)
                self.assertEqual(text[i:], rng.GetText())

    def test_missing_line_rects_do_not_jump_across_right_margin(self):
        self.assertIsNone(self.capturer._hit_in_element(_MissingLineRects(self.TEXT), 90, 50))

    def test_reading_starts_at_the_clicked_line_below_hidden_lines(self):
        # 1, 2 行目は隠れている。4 行目 (y=60..80) の 3 文字目 (x=16..24) を押す
        rng, verified = self.capturer._start_range_at_point(
            None, 20, 70, seed=_HiddenHeadRange(self.TEXT))
        self.assertTrue(verified)
        self.assertEqual(self.TEXT[32:40], rng.GetText())

    def test_the_first_visible_line_can_be_clicked(self):
        rng, verified = self.capturer._start_range_at_point(
            None, 0, 50, seed=_HiddenHeadRange(self.TEXT))
        self.assertTrue(verified)
        self.assertEqual(self.TEXT[20:30], rng.GetText())


class _FakeNode:
    def __init__(self, kind, name="", cls="", rect=(0, 0, 100, 100), children=(),
                 parent=None):
        self.ControlTypeName = kind
        self.Name = name
        self.ClassName = cls
        self.BoundingRectangle = _FakeRect(*rect)
        self._children = list(children)
        self._parent = parent

    def GetChildren(self):
        return self._children

    def GetParentControl(self):
        return self._parent


class EmptyPageTests(unittest.TestCase):
    def test_an_empty_chrome_page_container_is_detected(self):
        node = _FakeNode("PaneControl", "Chrome Legacy Window",
                         "Chrome_RenderWidgetHostHWND")
        self.assertTrue(capture._is_empty_page(node))

    def test_a_page_container_with_content_is_not_empty(self):
        doc = _FakeNode("DocumentControl")
        node = _FakeNode("PaneControl", "Chrome Legacy Window",
                         "Chrome_RenderWidgetHostHWND", children=[doc])
        self.assertFalse(capture._is_empty_page(node))

    def test_other_leaf_panes_are_not_empty_pages(self):
        self.assertFalse(capture._is_empty_page(_FakeNode("PaneControl", "メモ")))
        self.assertFalse(capture._is_empty_page(None))


class _TextDoc(_FakeNode):
    """TextPattern で text を返す文書。"""

    def __init__(self, text, **kw):
        super().__init__("DocumentControl", rect=(0, 100, 1000, 1000), **kw)
        self._text = text

    def GetPattern(self, _):
        doc = self

        class _Pattern:
            class DocumentRange:
                @staticmethod
                def GetText(_n):
                    return doc._text
        return _Pattern


def _link(parent, *children):
    parent._children = list(children)
    for c in children:
        c._parent = parent
    return parent


class StaleTabPageTests(unittest.TestCase):
    """Chrome がタブ切り替え後も前のタブのページの入れ物を返す場合。"""

    def setUp(self):
        host_cls = "Chrome_RenderWidgetHostHWND"
        self.window = _FakeNode("WindowControl", "【AIニュース】朝刊 - Google Chrome",
                                rect=(0, 0, 1000, 1000))
        # 表示中のタブ: ウィンドウ > 枠 > 枠 > 入れ物 > 文書
        self.new_doc = _FakeNode("DocumentControl", "【AIニュース】朝刊",
                                 rect=(0, 100, 1000, 1000))
        self.new_host = _FakeNode("PaneControl", "Chrome Legacy Window", host_cls,
                                  rect=(0, 100, 1000, 1000))
        _link(self.new_host, self.new_doc)
        toolbar = _FakeNode("PaneControl", rect=(0, 0, 1000, 100))
        placeholder = _FakeNode("DocumentControl", rect=(0, 100, 1000, 1000))
        inner = _link(_FakeNode("PaneControl", rect=(0, 100, 1000, 1000)),
                      placeholder, self.new_host)
        region = _link(_FakeNode("PaneControl", rect=(0, 0, 1000, 1000)), toolbar, inner)
        _link(self.window, region)
        # 前のタブの取り残された入れ物: ウィンドウ直下にぶら下がる
        self.old_doc = _FakeNode("DocumentControl", "Bond 保育システム",
                                 rect=(0, 100, 1000, 1000))
        self.old_text = _FakeNode("TextControl", "前のページの本文", parent=self.old_doc)
        self.old_doc._children = [self.old_text]
        self.old_host = _FakeNode("PaneControl", "Chrome Legacy Window", host_cls,
                                  children=[self.old_doc], parent=self.window)
        self.old_doc._parent = self.old_host
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)

    def test_a_page_host_hanging_directly_under_the_window_is_detached(self):
        host, doc = capture._page_host_of(self.old_text)
        self.assertIs(self.old_host, host)
        self.assertIs(self.old_doc, doc)
        self.assertIs(self.window, capture._detached_window(host))

    def test_the_page_host_of_the_shown_tab_is_not_detached(self):
        host, doc = capture._page_host_of(self.new_doc)
        self.assertIs(self.new_host, host)
        self.assertIsNone(capture._detached_window(host))

    def test_the_shown_tab_page_is_found_from_the_window(self):
        found = capture._active_page_document(self.window, 500, 500, self.old_doc)
        self.assertIs(self.new_doc, found)

    def test_the_old_page_is_never_returned_as_the_shown_one(self):
        self.new_host._children = [self.old_doc]
        self.assertIsNone(
            capture._active_page_document(self.window, 500, 500, self.old_doc))

    def test_reading_moves_to_the_shown_tab_page(self):
        target = _FakeNode("TextControl", "今のページの本文", parent=self.new_doc)
        self.capturer._search_by_rect = lambda root, x, y, log=None: (
            target if root is self.new_doc else None)
        node, leaf = self.capturer._leave_stale_page(self.old_text, 500, 500, [])
        self.assertIs(target, node)
        self.assertTrue(leaf)

    def test_it_fails_rather_than_reading_the_old_page(self):
        self.new_host._children = []
        self.assertIs(False, self.capturer._leave_stale_page(self.old_text, 500, 500, []))

    def test_a_detached_page_with_the_window_title_is_read_as_is(self):
        self.window.Name = "Bond 保育システム - Google Chrome"
        self.assertIsNone(self.capturer._leave_stale_page(self.old_text, 500, 500, []))

    def test_a_blank_page_stacked_in_front_is_skipped(self):
        # Claude デスクトップ: 表示中のページの手前に、同じ枠の下で空の入れ物が重なる
        blank = _TextDoc("￼")
        front = _FakeNode("PaneControl", "Chrome Legacy Window",
                          "Chrome_RenderWidgetHostHWND", rect=(0, 100, 1000, 1000))
        _link(front, blank)
        inner = self.new_host._parent
        _link(inner, *(inner._children + [front]))
        target = _FakeNode("TextControl", "今のページの本文", parent=self.new_doc)
        self.capturer._search_by_rect = lambda root, x, y, log=None: (
            target if root is self.new_doc else None)
        node, _ = self.capturer._leave_stale_page(blank, 500, 500, [])
        self.assertIs(target, node)

    def test_a_page_with_content_under_the_tab_frame_is_left_alone(self):
        self.assertIsNone(self.capturer._leave_stale_page(self.new_doc, 500, 500, []))

    def test_blank_means_only_placeholders_or_spaces(self):
        self.assertTrue(capture._is_blank_document(_TextDoc("￼\n ")))
        self.assertFalse(capture._is_blank_document(_TextDoc("本文")))
        self.assertFalse(capture._is_blank_document(_FakeNode("DocumentControl")))

    def test_pages_outside_chrome_are_left_alone(self):
        self.assertIsNone(self.capturer._leave_stale_page(
            _FakeNode("TextControl", "メモ帳"), 500, 500, []))


class EmptyHostBesidePageTests(unittest.TestCase):
    """Chrome が同じ枠の下に、空の入れ物と中身のあるページの入れ物を並べる場合。"""

    HOST = ("PaneControl", "Chrome Legacy Window", "Chrome_RenderWidgetHostHWND")

    def setUp(self):
        rect = (0, 100, 1000, 1000)
        self.window = _FakeNode("WindowControl", "ポスト / X - Google Chrome",
                                rect=(0, 0, 1000, 1000))
        self.empty = _FakeNode(*self.HOST, rect=rect)
        self.doc = _TextDoc("投稿の本文")
        self.text = _FakeNode("TextControl", "投稿の本文", rect=(100, 400, 900, 600),
                              parent=self.doc)
        self.doc._children = [self.text]
        self.host = _link(_FakeNode(*self.HOST, rect=rect), self.doc)
        self.frame = _link(_FakeNode("PaneControl", rect=rect), self.empty, self.host)
        _link(self.window, self.frame)
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)

    def test_descending_prefers_the_host_that_has_a_page(self):
        node, depth, leaf = self.capturer._resolve_click_target(self.frame, 500, 500)
        self.assertIs(self.text, node)
        self.assertTrue(leaf)

    def test_an_empty_host_is_still_returned_when_it_is_the_only_one(self):
        self.frame._children = [self.empty]
        node, depth, _ = self.capturer._resolve_click_target(self.frame, 500, 500)
        self.assertIs(self.empty, node)
        self.assertEqual(1, depth)

    def test_the_page_beside_an_empty_host_is_searched(self):
        self.capturer._search_by_rect = lambda root, x, y, log=None: (
            self.text if root is self.doc else None)
        self.assertIs(self.text,
                      self.capturer._page_beside_empty(self.empty, 500, 500, []))

    def test_it_gives_up_when_no_other_host_has_a_page(self):
        self.frame._children = [self.empty]
        self.assertIsNone(self.capturer._page_beside_empty(self.empty, 500, 500, []))

    def test_a_leftover_host_directly_under_the_window_is_not_used(self):
        # 前のタブの取り残し(ウィンドウ直下)を、今のページとして読まない
        self.frame._children = [self.empty]
        old = _link(_FakeNode(*self.HOST, rect=(0, 100, 1000, 1000)), _TextDoc("前のページ"))
        _link(self.window, self.frame, old)
        self.assertIsNone(self.capturer._page_beside_empty(self.empty, 500, 500, []))

    def test_waking_a_host_without_a_window_handle_does_nothing(self):
        capture._wake_page(self.empty)   # NativeWindowHandle が無くても例外にしない
        capture._wake_page(None)


class LineHeadSnapTests(unittest.TestCase):
    """行の 2 文字目を押したら、先頭の 1 文字を落とさず行頭から読む。"""

    TEXT = "全国展開している動物カフェにいるギンバトです"

    def setUp(self):
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)

    def _head(self, x, y=10):
        return self.capturer._refine_to_click_char(_FakeRange(self.TEXT), x, y).GetText()

    def test_the_second_character_of_a_line_reads_from_the_line_head(self):
        # 以前は「国展開している…」と読み始めていた
        self.assertEqual(self.TEXT, self._head(12))

    def test_the_third_character_onward_starts_at_the_clicked_character(self):
        self.assertEqual(self.TEXT[2:], self._head(20))
        self.assertEqual(self.TEXT[3:], self._head(28))


class CoverImageTests(unittest.TestCase):
    def test_a_tall_image_is_a_cover(self):
        self.assertTrue(capture._is_cover_image(
            _FakeNode("ImageControl", rect=(1900, 181, 2300, 1241))))

    def test_a_small_image_or_text_is_not_a_cover(self):
        self.assertFalse(capture._is_cover_image(
            _FakeNode("ImageControl", rect=(0, 0, 40, 40))))
        self.assertFalse(capture._is_cover_image(
            _FakeNode("TextControl", rect=(0, 0, 400, 1000))))

    def test_the_document_of_a_node_is_found_by_walking_up(self):
        doc = _FakeNode("DocumentControl")
        group = _FakeNode("GroupControl", parent=doc)
        image = _FakeNode("ImageControl", parent=group)
        self.assertIs(doc, capture._document_of(image))
        self.assertIsNone(capture._document_of(_FakeNode("GroupControl")))


class SmallestContainingTests(unittest.TestCase):
    def test_the_smallest_rect_containing_the_point_wins(self):
        rects = [(0, 0, 1000, 1000), (100, 100, 300, 130), (0, 0, 0, 0)]
        self.assertEqual(1, _smallest_containing(rects, 150, 110))

    def test_parents_that_do_not_enclose_the_point_are_irrelevant(self):
        # X は文書直下の入れ物がクリック位置を矩形に含まない(高さ 0 など)
        rects = [(0, 0, 1000, 0), (100, 100, 300, 130)]
        self.assertEqual(1, _smallest_containing(rects, 150, 110))

    def test_the_deeper_one_wins_among_equal_sizes(self):
        rects = [(100, 100, 300, 130), (100, 100, 300, 130)]
        self.assertEqual(1, _smallest_containing(rects, 150, 110))

    def test_none_when_nothing_contains_the_point(self):
        self.assertIsNone(_smallest_containing([(0, 0, 10, 10)], 150, 110))


class TilingSlotsTests(unittest.TestCase):
    """X の実測値: 1 件だけ 463px 古い位置を報告していた投稿を見抜けるか。"""

    RECTS = [
        (0, -1269, 600, -1147),
        (0, -1147, 600, -1004),
        (0, -1004, 600, -861),
        (0, -861, 600, -156),
        (0, -619, 600, -476),    # 本来は -156..-13。463px 古い
        (0, -13, 600, 130),
        (0, 130, 600, 252),
    ]

    def test_the_stale_item_gets_its_real_slot_and_its_shift(self):
        slots = _tiling_slots(self.RECTS)
        self.assertEqual((-156, -13, -463), slots[4])

    def test_items_reported_correctly_have_no_shift(self):
        slots = _tiling_slots(self.RECTS)
        self.assertEqual([0] * 6, [slots[i][2] for i in (0, 1, 2, 3, 5, 6)])
        self.assertEqual((-13, 130, 0), slots[5])

    def test_zero_height_items_are_ignored(self):
        rects = self.RECTS[:3] + [(0, 0, 0, 0)] + self.RECTS[3:]
        self.assertEqual((-156, -13, -463), _tiling_slots(rects)[5])

    def test_a_horizontal_row_is_not_a_list(self):
        rects = [(i * 100, 50, i * 100 + 100, 80) for i in range(6)]
        self.assertIsNone(_tiling_slots(rects))

    def test_items_with_gaps_between_them_are_not_a_list(self):
        rects = [(0, i * 150 + i * i * 7, 600, i * 150 + i * i * 7 + 100)
                 for i in range(6)]
        self.assertIsNone(_tiling_slots(rects))

    def test_too_few_items_are_not_judged(self):
        self.assertIsNone(_tiling_slots(self.RECTS[:3]))


class _FakeItem:
    def __init__(self, rect):
        self.BoundingRectangle = _FakeRect(*rect)
        self.ControlTypeName = "GroupControl"

    def GetChildren(self):
        return []

    def GetRuntimeId(self):
        return id(self)


class RetargetThresholdTests(unittest.TestCase):
    def setUp(self):
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)

    def test_a_small_gap_before_an_item_is_not_treated_as_stale(self):
        # Claude の実測: 最後のメッセージだけ 7px の余白があり、補正すると
        # クリック位置が余白へ外れて取得失敗になっていた
        rects = [(0, i * 100, 600, i * 100 + 100) for i in range(12)]
        rects.append((0, 1207, 600, 1400))
        children = [_FakeItem(r) for r in rects]
        self.assertIsNone(self.capturer._retarget_in_list(children, 300, 1300))

    def test_a_large_shift_is_still_corrected(self):
        children = [_FakeItem(r) for r in TilingSlotsTests.RECTS]
        fixed = self.capturer._retarget_in_list(children, 300, -100)
        self.assertIsNotNone(fixed)
        self.assertIs(children[4], fixed[0])
        self.assertEqual(-100 - 463, fixed[2])

    def test_an_item_whose_rect_holds_the_click_is_not_moved(self):
        # X の実測: 先頭の投稿が後から 60px 伸び、下の投稿すべてが古い位置のまま
        # 多数派になった。正しく報告している先頭の投稿が「+60px ずれ」と出るが、
        # 押した位置はその投稿の矩形の中にある。補正すると数行先から読んでいた
        rects = [(0, 60, 600, 460)]
        rects += [(0, 400 + i * 100, 600, 500 + i * 100) for i in range(8)]
        children = [_FakeItem(r) for r in rects]
        log = []
        self.assertIsNone(self.capturer._retarget_in_list(children, 300, 100, log))
        self.assertIn("見送り", log[0])


class _BlockRange(_LineRange):
    """入れ物を表す 1 文字(￼)だけの範囲。矩形は入れ物全体 (y=0..1000)。"""

    def __init__(self):
        super().__init__("￼")

    def Clone(self):
        return _BlockRange()

    def ExpandToEnclosingUnit(self, unit, waitTime=0):
        pass

    def GetBoundingRectangles(self):
        return [_FakeRect(0, 0, 600, 1000)]


class _PointPattern:
    def __init__(self, found):
        self.found = found

    def RangeFromPoint(self, x, y):
        return self.found.Clone()


class EmbeddedBlockSeedTests(unittest.TestCase):
    """押した位置に会話全体の入れ物が返ったとき(Claude デスクトップの実測)。"""

    TEXT = "0123456789" * 6

    def setUp(self):
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)

    def test_a_block_placeholder_is_recognised(self):
        self.assertTrue(capture._is_embedded_block(_BlockRange(), 500))
        # 本文の 1 行や、クリック位置を含まない入れ物は当てはまらない
        self.assertFalse(capture._is_embedded_block(_LineRange(self.TEXT, 0, 10), 10))
        self.assertFalse(capture._is_embedded_block(_BlockRange(), 1500))

    def test_the_line_is_taken_from_the_point_instead_of_the_block(self):
        # 以前は入れ物の矩形がクリック位置を含むので「一致」とし、先頭から読んでいた
        pattern = _PointPattern(_LineRange(self.TEXT, 30, 40))
        rng, verified = self.capturer._start_range_at_point(
            pattern, 20, 70, seed=_BlockRange())
        self.assertTrue(verified)
        self.assertEqual(self.TEXT[32:40], rng.GetText())

    def test_the_block_is_kept_when_the_point_gives_nothing_better(self):
        rng, verified = self.capturer._start_range_at_point(
            _PointPattern(_BlockRange()), 20, 70, seed=_BlockRange())
        self.assertTrue(verified)
        self.assertEqual("￼", rng.GetText())


class _Element:
    ControlTypeName = "GroupControl"


class PaddingClickTests(unittest.TestCase):
    """表のセルなど、要素の文字のすぐ下の余白を押した場合(freee の実測)。"""

    def setUp(self):
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=False)
        self.cell = _FakeRange("売掛金" + "x" * 50, 0, 3)   # 1 行目 (y=0..20)
        self.capturer._range_from_child = lambda pattern, child: self.cell.Clone()
        self.capturer._start_range_at_point = (
            lambda pattern, x, y, log=None, seed=None: (_FakeRange("無関係"), False))

    def _read_with_document(self, control, y):
        class _Pattern:
            DocumentRange = _FakeRange("売掛金" + "x" * 50)
        return self.capturer._read_to_boundary(
            _Pattern(), control, None, 10, y, coarse=True, log=[])

    def test_clicking_just_below_the_text_reads_from_the_element(self):
        text = self._read_with_document(_Element(), 35)
        self.assertTrue(text.startswith("売掛金"))

    def test_a_click_far_from_the_text_still_fails(self):
        self.assertEqual("", self._read_with_document(_Element(), 120))

    def test_the_document_itself_is_not_an_element_to_fall_back_to(self):
        doc = _Element()
        doc.ControlTypeName = "DocumentControl"
        self.assertEqual("", self._read_with_document(doc, 35))


class CountOnlyTests(unittest.TestCase):
    def test_counter_only_text_has_no_content(self):
        self.assertFalse(_has_content("133 663 3.5万"))
        self.assertFalse(_has_content("12\n133\n\ufffc"))

    def test_text_with_a_body_line_has_content(self):
        self.assertTrue(_has_content("なるほど\n227\nうーん"))
        self.assertTrue(_has_content("本文です。\n12"))


class DebugLogRobustnessTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.log = os.path.join(self.dir.name, "debug.log")
        self._saved = capture.DEBUG_LOG
        capture.DEBUG_LOG = self.log
        self.addCleanup(setattr, capture, "DEBUG_LOG", self._saved)
        self.capturer = TextCapturer(lambda t: None, lambda: None, debug=True)

    def _read(self):
        with open(self.log, encoding="utf-8") as f:
            return f.read()

    def test_only_the_latest_entries_are_kept(self):
        for i in range(capture.DEBUG_KEEP + 5):
            self.capturer._write_debug(i, i, f"t{i}", [f"l{i}"])
        text = self._read()
        self.assertEqual(capture.DEBUG_KEEP, text.count(capture.DEBUG_SEP))
        self.assertIn(f"click=({capture.DEBUG_KEEP + 4},", text)
        self.assertNotIn("click=(0,0)", text)

    def test_a_corrupted_log_does_not_raise_and_is_recovered(self):
        with open(self.log, "wb") as f:
            f.write(b"\xff\xfe" + capture.DEBUG_SEP.encode() + b"\x80\x81")
        self.capturer._write_debug(1, 2, "ok", ["l"])
        self.assertIn("click=(1,2)", self._read())

    def test_text_with_a_lone_surrogate_does_not_raise(self):
        self.capturer._write_debug(1, 2, "a" + chr(0xD800) + "b", ["x" + chr(0xDC00)])
        self.assertIn("click=(1,2)", self._read())


if __name__ == "__main__":
    unittest.main()

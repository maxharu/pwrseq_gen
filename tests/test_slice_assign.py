"""slice 索引指派的純模型邏輯（core.slice_assign）。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pytest

from core.config_models import ConditionConfig, InputWaveSlice, Parameter, SliceGroup
from core.slice_assign import (
    ADD_GROUP,
    ELSE_GROUP,
    format_index_ranges,
    reassign_slice_row,
    slice_axis_size,
    slice_group_label,
    slice_group_title,
    slice_row_groups,
)


def _group(rows, axis="row"):
    return SliceGroup(rows=list(rows), axis=axis)


class TestLabels:
    def test_labels_run_a_to_z_then_numbered(self):
        assert [slice_group_label(i) for i in (0, 1, 25)] == ["A", "B", "Z"]
        assert slice_group_label(26) == "G27"


class TestFormatIndexRanges:
    @pytest.mark.parametrize(
        "indices, text",
        [
            ([], ""),
            ([3], "3"),
            ([0, 1, 2, 5], "0-2,5"),
            ([5, 0, 2, 1], "0-2,5"),
            ([0, 2, 4], "0,2,4"),
            ([1, 1, 2], "1-2"),
        ],
    )
    def test_compresses_consecutive_runs(self, indices, text):
        assert format_index_ranges(indices) == text


class TestTitlesAndSizes:
    def test_group_title_shows_axis_and_compressed_indices(self):
        assert slice_group_title("A", "row", [0, 1, 2, 5]) == "A (row 0-2,5)"
        assert slice_group_title("else", "col", [3, 4]) == "else (col 3-4)"
        assert slice_group_title("else", "row", []) == "else"

    def test_axis_size_reads_the_parameter_of_that_axis(self):
        params = [Parameter("ROWS", 4), Parameter("COLS", 2)]
        assert slice_axis_size(["ROWS", "COLS"], "row", params) == 4
        assert slice_axis_size(["ROWS", "COLS"], "col", params) == 2
        assert slice_axis_size(["ROWS"], "col", params) == 1
        assert slice_axis_size(["MISSING"], "row", params) == 1


class TestRowGroups:
    def test_unassigned_rows_are_else(self):
        assert slice_row_groups([_group([1])], 3) == [ELSE_GROUP, 1, ELSE_GROUP]

    def test_rows_beyond_size_are_ignored(self):
        assert slice_row_groups([_group([0, 5])], 2) == [1, ELSE_GROUP]


class TestReassign:
    def test_add_group_appends_new_group_with_the_row(self):
        new = _group([])
        result = reassign_slice_row([], "row", 3, 1, ADD_GROUP, new)
        assert result == [new] and new.rows == [1]

    def test_move_row_to_existing_group_and_to_else(self):
        a, b = _group([0]), _group([1])
        result = reassign_slice_row([a, b], "row", 3, 2, 1, _group([]))
        assert [g.rows for g in result] == [[0, 2], [1]]
        result = reassign_slice_row(result, "row", 3, 0, ELSE_GROUP, _group([]))
        assert [g.rows for g in result] == [[2], [1]]

    def test_group_without_rows_is_removed_with_its_payload(self):
        a = _group([0])
        a.cond = ConditionConfig(depends_on_hi_groups=[["X"]])
        b = _group([1])
        result = reassign_slice_row([a, b], "row", 2, 0, ELSE_GROUP, _group([]))
        assert result == [b]  # A 被移除，B 順位前移成為 A

    def test_existing_groups_keep_their_payload_object(self):
        a = _group([0])
        result = reassign_slice_row([a], "row", 3, 2, 1, _group([]))
        assert result[0] is a

    def test_axis_is_written_to_every_kept_group(self):
        a = _group([0], axis="row")
        result = reassign_slice_row([a], "col", 3, 1, 1, _group([], axis="col"))
        assert result[0].axis == "col"

    def test_works_for_input_wave_slices(self):
        a = InputWaveSlice(rows=[0])
        new = InputWaveSlice(rows=[], axis="col")
        result = reassign_slice_row([a], "col", 2, 1, ADD_GROUP, new)
        assert [g.rows for g in result] == [[0], [1]]
        assert all(g.axis == "col" for g in result)

"""One physical input may have both a native reader and a protected literal reader."""
from __future__ import annotations

import copy

import pytest

from infini_local.pipelines.context.author_source_notation import compact_author_source_text
from prompt_packet_helpers import expand_native_source_references


@pytest.mark.parametrize("literal", ["generatedParent", "tooltipSource", "tooltipLines"])
def test_shared_python_rows_do_not_rewrite_literal_occurrences(literal):
    body = "MarkConditionalEffect(source);\r\n" * 100
    first = {"method": "M", "coverage": "whole_method", "code": body + "RunFirst();"}
    second = {**first, "code": body + "RunSecond();"}
    source = {"records": [first, second], literal: [first]}
    before = copy.deepcopy(source)
    compact = compact_author_source_text(source)
    assert source == before
    assert compact[literal] == before[literal]
    assert "nativeSourceText" in compact
    assert expand_native_source_references(compact)["records"] == before["records"]
    compact[literal][0]["code"] = "changed"
    assert source == before and expand_native_source_references(compact)["records"] == before["records"]

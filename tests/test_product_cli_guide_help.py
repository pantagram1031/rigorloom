# -*- coding: utf-8 -*-
"""Tests for dynamic ``rigorloom --help`` and ``rigorloom guide --help`` output."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime" / "scripts"))

import rt_cli_product
import rt_toolset

UNINSTALLED_WRITING_TOPICS = ("gongmun", "report", "forms", "layout", "writing", "workflow")


def test_guide_topics_helper_reflects_empty_and_populated_knowledge_dir(monkeypatch, tmp_path):
    empty = tmp_path / "knowledge"
    empty.mkdir()
    (empty / "_index.md").write_text("<!-- placeholder -->\n", encoding="utf-8")
    monkeypatch.setattr(rt_toolset, "KNOWLEDGE_DIR", empty)

    assert rt_toolset.guide_topics() == [rt_toolset.OPS_TOPIC]

    (empty / "gongmun.md").write_text("# 공문\n", encoding="utf-8")
    (empty / "report.md").write_text("# 보고서\n", encoding="utf-8")
    assert rt_toolset.guide_topics() == ["gongmun", rt_toolset.OPS_TOPIC, "report"]


def test_help_and_guide_help_with_empty_knowledge_dir(monkeypatch, tmp_path, capsys):
    empty = tmp_path / "knowledge"
    empty.mkdir()
    (empty / "_index.md").write_text("<!-- placeholder -->\n", encoding="utf-8")
    monkeypatch.setattr(rt_toolset, "KNOWLEDGE_DIR", empty)

    assert rt_cli_product.main(["--help"]) == 0
    top_help = capsys.readouterr().out
    assert "ops" in top_help
    assert "한국어 작성 안내 미설치" in top_help
    for topic in UNINSTALLED_WRITING_TOPICS:
        assert f"rigorloom guide {topic}" not in top_help

    assert rt_cli_product.main(["guide", "--help"]) == 0
    guide_help = capsys.readouterr().out
    assert "ops" in guide_help
    assert "rigorloom guide ops" in guide_help
    assert "한국어 작성 안내" in guide_help
    for topic in UNINSTALLED_WRITING_TOPICS:
        assert topic not in guide_help


def test_help_and_guide_help_with_populated_knowledge_dir(monkeypatch, tmp_path, capsys):
    populated = tmp_path / "knowledge"
    populated.mkdir()
    (populated / "_index.md").write_text("# 안내\n", encoding="utf-8")
    (populated / "gongmun.md").write_text("# 공문\n", encoding="utf-8")
    monkeypatch.setattr(rt_toolset, "KNOWLEDGE_DIR", populated)

    assert rt_cli_product.main(["--help"]) == 0
    top_help = capsys.readouterr().out
    assert "gongmun, ops" in top_help
    assert "한국어 작성 안내 미설치" not in top_help

    assert rt_cli_product.main(["guide", "--help"]) == 0
    guide_help = capsys.readouterr().out
    assert "gongmun, ops" in guide_help
    assert "rigorloom guide gongmun" in guide_help
    assert "한국어 작성 안내가 없습니다" not in guide_help
    assert "workflow" not in guide_help


def test_guide_ops_command_succeeds(monkeypatch, tmp_path, capsys):
    empty = tmp_path / "knowledge"
    empty.mkdir()
    monkeypatch.setattr(rt_toolset, "KNOWLEDGE_DIR", empty)

    assert rt_cli_product.main(["guide", "ops"]) == 0
    out = capsys.readouterr().out
    assert "replace" in out and "set" in out

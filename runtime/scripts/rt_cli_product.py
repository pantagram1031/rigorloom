#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Product verbs of the ``rigorloom`` command: the registry, driven by argv.

    rigorloom open 보고서.hwpx
    rigorloom read 보고서.hwpx --at t3
    rigorloom fill 신청서.hwpx --set 성명=홍길동 -o 신청서-작성.hwpx
    rigorloom save 보고서.hwpx            # write the draft over the file (asks)

Each verb parses its arguments into the SAME typed request the MCP server and
the agent send, and calls :func:`rt_tools.call`. Nothing about a document is
decided here; this module owns argv, the person-facing confirmation, and how a
result is printed.

The person's CLI reads files on disk (``--source disk``) and says when a draft
exists; ``--source draft`` reads the draft the way an agent does.

Legacy commands (``--root DIR open --path ...``, ``guard``, ``style``, ...)
never reach this module: ``cli.main`` routes them to the old parser
unchanged, so their argv, exit codes and stdout stay byte for byte.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

try:  # installed as rigorloom_runtime
    from . import rt_commit, rt_toolset  # rt_toolset registers the tools
    from .rt_cli_render import SHOW, candidates_line, person_error, shown
    from .rt_paths import STATE_MARKER, PathRefused, canonical, state_home
    from .rt_term import (Term, confirm, invisible_in, is_console, one_line, pad, prepare_stdio,
                          safe_text, save_question, undo_line, width)
    from .rt_tools import ERROR_EXIT, Context, ToolError, call, get, render_text
except ImportError:  # a checkout, runtime/scripts on sys.path
    import rt_commit
    import rt_toolset
    from rt_cli_render import SHOW, candidates_line, person_error, shown
    from rt_paths import STATE_MARKER, PathRefused, canonical, state_home
    from rt_term import (Term, confirm, invisible_in, is_console, one_line, pad, prepare_stdio,
                         safe_text, save_question, undo_line, width)
    from rt_tools import ERROR_EXIT, Context, ToolError, call, get, render_text

#: Verbs this module owns. ``open`` collides with the legacy protocol verb;
#: cli.main sends ``open`` here only when no global --root/--engine-root
#: appears in argv (every legacy ``open`` takes --root).
PRODUCT_VERBS = ("open", "outline", "read", "find", "edit", "fill", "new",
                 "preview", "check", "save", "changes", "undo", "convert", "guide",
                 "workflow", "mcp")

LEGACY_GLOBALS = ("--root", "--engine-root")
LEGACY_ALWAYS = ("install", "doctor", "guard", "style", "engine", "ui", "demo")

EXIT_OK, EXIT_USAGE, EXIT_REFUSED, EXIT_INTERNAL = 0, 2, 3, 4

WORKFLOW_SCRIPTS: dict[str, tuple[str, str, str]] = {
    "modules": (
        "pipeline/scripts/module_registry.py",
        "배포 모듈 활성화·목록 관리 (pipeline/scripts/module_registry.py)",
        "manage distribution module enablement (pipeline/scripts/module_registry.py)",
    ),
    "bootstrap": (
        "scripts/bootstrap.py",
        "개발 환경·프로필 초기화 및 스모크 점검 (scripts/bootstrap.py)",
        "verify interpreter, provision profile, and run smoke check (scripts/bootstrap.py)",
    ),
    "new-report": (
        "scripts/new_report.py",
        "새 보고서 작업공간 생성 (scripts/new_report.py)",
        "create a new report workspace (scripts/new_report.py)",
    ),
    "pipeline": (
        "modules/report/scripts/pipeline_ctl.py",
        "보고서 파이프라인 단계 제어 (modules/report/scripts/pipeline_ctl.py)",
        "control report pipeline stages and gates (modules/report/scripts/pipeline_ctl.py)",
    ),
}

#: The top-level help, one (usage, what it does) row per verb. Usage columns
#: are padded by terminal width, so Korean in a usage still lines up.
HELP_SECTIONS = (
    ("읽기", (
        ("open FILE", "문서 구조: 쪽, 글꼴, 제목, 표, 채울 칸과 주소"),
        ("read FILE [--at 주소]", "본문 읽기 (긴 글은 --cursor로 이어 읽기)"),
        ("find FILE 찾을말", "찾은 곳의 주소 표시"),
        ("preview FILE", "쪽 미리보기(PNG)"),
    )),
    ("쓰기 (원본은 save 전까지 그대로)", (
        ("edit FILE --op JSON", "고치기: set, replace, insert_after, delete, table.*"),
        ("fill FILE --set 칸=값", "양식 채우기 (서명·날인 칸은 건너뜀)"),
        ("new 내용.md", "마크다운으로 새 문서 만들기"),
        ("save FILE [--to 경로]", "초안을 파일로 저장 (덮어쓰기 전 확인, undo로 되돌리기)"),
        ("convert FILE -o OUT", "다른 형식으로 내보내기 (pdf, docx, md, png)"),
    )),
    ("점검과 기록", (
        ("check FILE", "문체·쪽 배치·글꼴 점검, 숫자 변경 확인"),
        ("changes [FILE]", "초안과 저장 기록"),
        ("undo FILE", "마지막 저장 되돌리기"),
        ("guide [주제]", "공문·보고서·양식 작성 안내"),
    )),
    ("워크플로 (체크아웃 전용)", (
        ("workflow <하위명령>", "modules, bootstrap, new-report, pipeline 실행"),
    )),
    ("에이전트", (
        ("mcp [--allow 폴더]", "에이전트가 이 명령들을 도구로 쓸 수 있도록 MCP 서버(stdio) 실행"),
    )),
)
HELP_TAIL = """\
공통 옵션: --json (JSON으로 출력)  --lang en|ko (도움말 언어, RIGORLOOM_LANG)  --color auto|always|never
명령마다 자세히: rigorloom <명령> --help

앱·설치: ui  doctor  engine  install  demo  guard  style
프로토콜 명령 (--root 필요): capabilities sessions open inspect read-region render
  render-prepare geometry events modules module-check propose validate plan
  request-approval approval approve reject apply candidates compare receipt verify
  자세히: rigorloom protocol --help
"""
HELP_SECTIONS_EN = (
    ("Read", (
        ("open FILE", "document outline: pages, fonts, headings, tables, fillable seats"),
        ("read FILE [--at ADDR]", "read document text (continue long text with --cursor)"),
        ("find FILE QUERY", "find matching text and print addresses"),
        ("preview FILE", "render page previews (PNG)"),
    )),
    ("Write (source stays untouched until save)", (
        ("edit FILE --op JSON", "edit draft: set, replace, insert_after, delete, table.*"),
        ("fill FILE --set KEY=VAL", "fill form seats (skips signature/seal seats)"),
        ("new CONTENT.md", "create a new document from Markdown"),
        ("save FILE [--to PATH]", "save draft to disk (asks before overwrite; undo supported)"),
        ("convert FILE -o OUT", "export to another format (pdf, docx, md, png)"),
    )),
    ("Check and history", (
        ("check FILE", "check style, layout, fonts, and protected facts"),
        ("changes [FILE]", "inspect drafts and save history"),
        ("undo FILE", "revert the last save"),
        ("guide [TOPIC]", "writing guides for gongmun, reports, and forms"),
    )),
    ("Workflow (checkout)", (
        ("workflow <SUBCMD>", "run modules, bootstrap, new-report, or pipeline"),
    )),
    ("Agent", (
        ("mcp [--allow DIR]", "run the stdio MCP server exposing these document tools"),
    )),
)
HELP_TAIL_EN = """\
Common options: --json (JSON output)  --lang en|ko (help language, RIGORLOOM_LANG)  --color auto|always|never
Per-command help: rigorloom <command> --help

App & install: ui  doctor  engine  install  demo  guard  style
Protocol commands (require --root): capabilities sessions open inspect read-region render
  render-prepare geometry events modules module-check propose validate plan
  request-approval approval approve reject apply candidates compare receipt verify
  Details: rigorloom protocol --help
"""
HELP_USAGE_COLUMNS = 24


def _normalize_lang(value: str | None) -> str | None:
    if value is None:
        return None
    low = value.strip().lower()
    if low in ("en", "en-us", "en_us", "english"):
        return "en"
    if low in ("ko", "ko-kr", "ko_kr", "korean"):
        return "ko"
    return None


def strip_lang(argv: list[str]) -> tuple[list[str], str | None, str | None]:
    """Strip --lang en|ko (or --lang=...) from argv, returning (cleaned, lang, error)."""
    cleaned: list[str] = []
    chosen: str | None = None
    error: str | None = None
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--":
            cleaned.extend(argv[i:])
            break
        if token == "--lang":
            if i + 1 >= len(argv):
                error = "--lang requires a value (en or ko)"
                i += 1
                continue
            norm = _normalize_lang(argv[i + 1])
            if norm is None:
                error = f"unsupported --lang value: {argv[i + 1]!r} (expected en or ko)"
            else:
                chosen = norm
            i += 2
            continue
        if token.startswith("--lang="):
            raw = token.split("=", 1)[1]
            norm = _normalize_lang(raw)
            if norm is None:
                error = f"unsupported --lang value: {raw!r} (expected en or ko)"
            else:
                chosen = norm
            i += 1
            continue
        cleaned.append(token)
        i += 1
    return cleaned, chosen, error


def resolve_lang(argv: list[str]) -> tuple[list[str], str, str | None]:
    cleaned, chosen, error = strip_lang(argv)
    if chosen is not None:
        return cleaned, chosen, error
    env_lang = _normalize_lang(os.environ.get("RIGORLOOM_LANG"))
    return cleaned, env_lang or "ko", error


def help_text(lang: str = "ko") -> str:
    if lang == "en":
        lines = ["usage: rigorloom [--lang en|ko] <command> [args ...]", "",
                 "rigorloom — edit Hangul, Word, and Markdown documents with an agent", ""]
        for title, rows in HELP_SECTIONS_EN:
            lines.append(title)
            for usage, what in rows:
                lines.append(f"  {pad(usage, HELP_USAGE_COLUMNS)}  {what}".rstrip())
            lines.append("")
        return "\n".join(lines) + "\n" + HELP_TAIL_EN
    lines = ["rigorloom — 에이전트와 함께 한글·워드·마크다운 문서를 편집하는 도구", ""]
    for title, rows in HELP_SECTIONS:
        lines.append(title)
        for usage, what in rows:
            lines.append(f"  {pad(usage, HELP_USAGE_COLUMNS)}  {what}".rstrip())
        lines.append("")
    return "\n".join(lines) + "\n" + HELP_TAIL


VERB_HELP_EN = {
    "open": ("Inspect pages, fonts, headings, tables, and fillable seats with their addresses.",
             ("rigorloom open report.hwpx",
              "rigorloom open form.hwpx --source draft")),
    "outline": ("Alias for open.", ("rigorloom outline report.hwpx",)),
    "read": ("Read document text with addresses. Use --cursor to continue long documents.",
             ("rigorloom read report.hwpx --at p12",
              "rigorloom read report.hwpx --at t3")),
    "find": ("Search for text and print the address of every match.",
             ("rigorloom find report.hwpx budget",
              'rigorloom find contract.hwpx "Article [0-9]+" --regex')),
    "edit": ("Edit the draft. The source file stays untouched until save.",
             ("""rigorloom edit report.hwpx --op '{"op":"replace","at":"p3","find":"old","with":"new"}'""",
              """rigorloom edit report.hwpx --op '{"op":"set","at":"p0","text":"Title"}' -o out.hwpx""")),
    "fill": ("Fill blank form seats while skipping signature/seal seats.",
             ("rigorloom fill form.hwpx --set Name=Alice --set Dept=Ops",
              "rigorloom fill form.hwpx --values values.json -o filled.hwpx")),
    "new": ("Create a new document from Markdown, optionally filling a form template.",
            ("rigorloom new draft.md -o report.hwpx",
             "rigorloom new draft.md --form template.hwpx -o out.hwpx")),
    "preview": ("Render document pages to PNG images (requires HWP engine).",
                ("rigorloom preview report.hwpx --page 1",
                 "rigorloom preview report.hwpx --source draft --changed")),
    "check": ("Check style, layout, fonts, and protected facts.",
              ("rigorloom check report.hwpx --source draft",
               "rigorloom check edited.hwpx --against orig.hwpx --pack gongmun")),
    "save": ("Save the draft to disk, recording previous bytes in history.",
             ("rigorloom save report.hwpx",
              "rigorloom save report.hwpx --to report-edited.hwpx")),
    "changes": ("Inspect drafts and save history, discard a draft, or clean old artifacts.",
                ("rigorloom changes report.hwpx",
                 "rigorloom changes clean --older-than 30")),
    "undo": ("Revert the last save if the file has not been modified externally.",
             ("rigorloom undo report.hwpx",)),
    "convert": ("Export a document to another format (pdf, docx, md, png, hwpx, hwp).",
                ("rigorloom convert report.hwpx --to pdf -o report.pdf",
                 "rigorloom convert report.hwpx --to docx -o report.docx")),
    "guide": ("Read writing guides for gongmun, reports, and forms.",
              ("rigorloom guide", "rigorloom guide gongmun")),
    "workflow": ("Run checkout workflow scripts (modules, bootstrap, new-report, pipeline).",
                 ("rigorloom workflow modules write-enabled --all",
                  "rigorloom workflow bootstrap",
                  "rigorloom workflow new-report --help")),
}


#: Each verb's own --help: what it does, then two command lines to copy.
VERB_HELP = {
    "open": ("쪽, 글꼴, 제목, 표, 채울 칸과 그 주소를 확인합니다.",
             ("rigorloom open 보고서.hwpx",
              "rigorloom open 신청서.hwpx --source draft")),
    "outline": ("open과 같습니다.", ("rigorloom outline 보고서.hwpx",)),
    "read": ("본문을 주소와 함께 읽습니다. 긴 글은 마지막 줄에 나오는 명령으로 이어 읽습니다.",
             ("rigorloom read 보고서.hwpx --at p12",
              "rigorloom read 보고서.hwpx --at t3")),
    "find": ("찾는 말이 나온 곳마다 주소를 표시합니다.",
             ("rigorloom find 보고서.hwpx 예산",
              'rigorloom find 계약서.hwpx "제[0-9]+조" --regex')),
    "edit": ("초안을 고칩니다. 원본 파일은 save 전까지 그대로입니다.\n"
             "작업: set, replace, insert_after, delete, table.set_cells, table.add_row, "
             "table.delete_row, style, char_shape(글자 모양), para_shape(문단 모양), "
             "numbering(개요·문단 번호, 글머리표), table.merge·table.split(셀 합치기·나누기), "
             "table.add_col·table.delete_col(칸 넣기·지우기), table.size(셀 너비·높이), "
             "page_setup(편집 용지·쪽 테두리·시작 쪽 번호), columns(다단), break(쪽·단·구역 나누기), "
             "header(머리말·꼬리말), page_number(쪽 번호 매기기), "
             "hide(감추기), new_number(새 번호로 시작), "
             "table.cell_style(셀 테두리·배경·정렬·여백·제목 셀), table.style(제목 줄 반복, 쪽 경계에서 나눔), "
             "table.formula(표 계산식), "
             "style.create(스타일 추가: 이름, 바탕 스타일, 글자 모양, 문단 모양), "
             "note(각주·미주), caption(표 캡션), "
             "bookmark(책갈피), link(하이퍼링크), toc(차례 만들기), picture(그림 크기·위치·배치)",
             ("""rigorloom edit 보고서.hwpx --op '{"op":"replace","at":"p3","find":"사본하여","with":"복사하여"}'""",
              """rigorloom edit 보고서.hwpx --op '{"op":"set","at":"p0","text":"2027년 업무계획"}' -o 보고서-수정.hwpx""")),
    "fill": ("양식의 빈칸을 채웁니다. 서명·날인·결재일 칸은 비워 두고 어떤 칸인지 알려 줍니다.",
             ("rigorloom fill 신청서.hwpx --set 성명=홍길동 --set 소속=총무과",
              "rigorloom fill 신청서.hwpx --values 값.json -o 신청서-작성.hwpx")),
    "new": ("마크다운으로 새 문서를 만듭니다. 양식 파일을 지정하면 그 양식에 내용을 채웁니다.",
            ("rigorloom new 초안.md -o 보고서.hwpx",
             "rigorloom new 초안.md --form 기안문양식.hwpx -o 기안문.hwpx")),
    "preview": ("쪽을 그림(PNG)으로 만듭니다. 한글 엔진이 있어야 합니다.",
                ("rigorloom preview 보고서.hwpx --page 1",
                 "rigorloom preview 보고서.hwpx --source draft --changed")),
    "check": ("문체, 쪽 배치, 글꼴을 점검하고 숫자·사실이 바뀌었는지 확인합니다.",
              ("rigorloom check 보고서.hwpx --source draft",
               "rigorloom check 보고서-수정.hwpx --against 보고서.hwpx --pack gongmun")),
    "save": ("초안을 파일로 저장합니다. 있는 파일을 덮어쓸 때는 먼저 묻고, "
             "이전 내용은 저장 기록에 남깁니다.",
             ("rigorloom save 보고서.hwpx",
              "rigorloom save 보고서.hwpx --to 보고서-수정.hwpx")),
    "changes": ("초안과 저장 기록을 봅니다. discard는 초안을 버리고, "
                "clean은 오래된 초안·미리보기·저장 기록을 지웁니다.",
                ("rigorloom changes 보고서.hwpx",
                 "rigorloom changes clean --older-than 30")),
    "undo": ("마지막 저장을 되돌립니다. 그 뒤에 파일이 바뀌었으면 되돌리지 않습니다.",
             ("rigorloom undo 보고서.hwpx",)),
    "convert": ("다른 형식으로 내보냅니다. -o로 지정한 파일의 확장자는 --to로 지정한 형식과 일치해야 합니다.",
                ("rigorloom convert 보고서.hwpx --to pdf -o 보고서.pdf",
                 "rigorloom convert 보고서.hwpx --to docx -o 보고서.docx")),
    "guide": ("공문·보고서·양식 작성 안내를 봅니다. 주제 없이 실행하면 주제 목록이 나옵니다.",
              ("rigorloom guide", "rigorloom guide gongmun")),
}


class _Help(argparse.RawDescriptionHelpFormatter):
    """argparse's layout with Korean section names."""

    _HEADINGS = {"positional arguments": "인자", "options": "옵션",
                 "optional arguments": "옵션"}

    def start_section(self, heading):
        super().start_section(self._HEADINGS.get(heading, heading))

    def add_usage(self, usage, actions, groups, prefix=None):
        super().add_usage(usage, actions, groups, "사용법: " if prefix is None else prefix)

    def format_help(self) -> str:
        # argparse pads by character count; a Korean metavar is two columns
        # per character, so pull its help text back to the shared column.
        out = []
        for line in super().format_help().split("\n"):
            m = re.match(r"^(\s+)(-\S.*?)( {2,})(\S.*)$", line)
            if m:
                extra = width(m.group(2)) - len(m.group(2))
                gap = m.group(3)
                if extra > 0 and len(gap) - extra >= 2:
                    line = m.group(1) + m.group(2) + gap[extra:] + m.group(4)
            out.append(line)
        return "\n".join(out)


def _verb(sub, name: str, summary: str, lang: str = "ko") -> argparse.ArgumentParser:
    if lang == "en":
        what, examples = VERB_HELP_EN[name]
        epilog = "Examples:\n" + "\n".join(f"  {line}" for line in examples)
        return sub.add_parser(name, help=summary, description=what, epilog=epilog,
                              formatter_class=argparse.RawDescriptionHelpFormatter, add_help=False)
    what, examples = VERB_HELP[name]
    epilog = "예:\n" + "\n".join(f"  {line}" for line in examples)
    return sub.add_parser(name, help=summary, description=what, epilog=epilog,
                          formatter_class=_Help, add_help=False)


def _first_verb(argv: list[str]) -> str | None:
    cleaned, _, _ = strip_lang(argv)
    for token in cleaned:
        if token == "--":
            return None
        if token.startswith("-"):
            continue
        return token
    return None


def _has_legacy_global(argv: list[str]) -> bool:
    for token in argv:
        if token == "--":
            return False
        if token in LEGACY_GLOBALS or any(token.startswith(g + "=") for g in LEGACY_GLOBALS):
            return True
    return False


def is_product(argv: list[str]) -> bool:
    """Does this argv belong to the product verbs (not the legacy parser)?"""
    cleaned, _, _ = strip_lang(argv)
    verb = _first_verb(cleaned)
    if verb == "workflow":
        return True
    if _has_legacy_global(cleaned):
        return False
    return verb in PRODUCT_VERBS


def wants_product_help(argv: list[str]) -> bool:
    cleaned, _, lang_err = strip_lang(argv)
    if lang_err and not cleaned:
        return True
    return cleaned in (["--help"], ["-h"], ["help"], [])


def is_unknown(argv: list[str], legacy_commands) -> bool:
    """A first word that is neither a product verb nor a legacy command.

    Without this, a typo (``opn``) fell through to the protocol parser and
    printed its English list of 28 internal commands.
    """
    cleaned, _, _ = strip_lang(argv)
    if not cleaned or cleaned[0].startswith("-"):
        return False
    return cleaned[0] not in PRODUCT_VERBS and cleaned[0] not in legacy_commands \
        and cleaned[0] not in ("protocol", "help")


def _unknown(word: str, lang: str = "ko") -> "_Usage":
    import difflib
    known = list(PRODUCT_VERBS) + list(LEGACY_ALWAYS)
    near = difflib.get_close_matches(word, known, n=1, cutoff=0.6)
    if lang == "en":
        if near:
            return _Usage(f"Unknown command: {word} (did you mean {near[0]}?)",
                          "Command list: rigorloom --lang en --help")
        return _Usage(f"Unknown command: {word}", "Command list: rigorloom --lang en --help")
    if near:
        return _Usage(f"알 수 없는 명령입니다: {word} (혹시 {near[0]}?)",
                      f"명령 목록: rigorloom --help")
    return _Usage(f"알 수 없는 명령입니다: {word}", "명령 목록: rigorloom --help")


# --------------------------------------------------------------------------
# argv -> typed request
# --------------------------------------------------------------------------

def _common(p: argparse.ArgumentParser, *, source: bool = False, lang: str = "ko") -> None:
    if lang == "en":
        p.add_argument("-h", "--help", action="help", help="show this help message and exit")
        p.add_argument("--json", action="store_true", help="print result as JSON")
        p.add_argument("--lang", choices=("en", "ko"), default=None, help="help language (en or ko; env: RIGORLOOM_LANG)")
        if source:
            p.add_argument("--source", choices=("disk", "draft"), default="disk",
                           help="read saved file (disk, default) or active draft (draft)")
        p.add_argument("--color", choices=("auto", "always", "never"), default="auto",
                       help="color output (default: auto)")
        p.add_argument("--debug", action="store_true", help=argparse.SUPPRESS)
        return
    p.add_argument("-h", "--help", action="help", help="이 도움말")
    p.add_argument("--json", action="store_true", help="결과를 JSON으로 출력 (프로그램·에이전트용)")
    p.add_argument("--lang", choices=("en", "ko"), default=None, help="도움말 언어 (en 또는 ko, 환경변수 RIGORLOOM_LANG)")
    if source:
        p.add_argument("--source", choices=("disk", "draft"), default="disk",
                       help="저장된 파일(disk, 기본값) 또는 초안(draft) 읽기")
    p.add_argument("--color", choices=("auto", "always", "never"), default="auto",
                   help="색상 표시 (기본값 auto는 터미널에서만 색을 사용)")
    p.add_argument("--debug", action="store_true", help=argparse.SUPPRESS)


class _Parser(argparse.ArgumentParser):
    """argparse, but a wrong command line is a _Usage, not a print-and-exit."""

    def error(self, message: str):  # noqa: D401 - argparse API
        verb = self.prog.split()[-1] if " " in self.prog else ""
        raise _Usage(f"명령을 해석하지 못했습니다: {message}",
                     f"도움말: rigorloom {verb} --help".replace("  ", " "))


def _parser(lang: str = "ko") -> argparse.ArgumentParser:
    en = lang == "en"
    root = _Parser(prog="rigorloom", add_help=False)
    sub = root.add_subparsers(dest="verb", required=True)

    for name in ("open", "outline"):
        p = _verb(sub, name, "document outline" if en else "문서 구조", lang=lang)
        p.add_argument("path", metavar="FILE", help="document to open" if en else "열 문서")
        _common(p, source=True, lang=lang)

    p = _verb(sub, "read", "read text" if en else "본문 읽기", lang=lang)
    p.add_argument("path", metavar="FILE", help="document to read" if en else "읽을 문서")
    p.add_argument("--at", metavar="ADDR" if en else "주소",
                   help="read only this address (p12, t3, t3/r2/c1, place:name)" if en
                   else "이 주소만 읽기 (p12, t3, t3/r2/c1, place:성명)")
    p.add_argument("--cursor", help="resume token from the previous output" if en
                   else "이어 읽을 위치 (이전 출력의 마지막 줄에 표시)")
    p.add_argument("--max-chars", type=int, metavar="CHARS" if en else "글자수",
                   help="maximum characters per read" if en else "한 번에 읽을 최대 글자 수")
    p.add_argument("--runs", action="store_true",
                   help="include character formatting (bold, font, etc.)" if en else "글자 모양(굵게, 글꼴 등)도 표시")
    _common(p, source=True, lang=lang)

    p = _verb(sub, "find", "find text" if en else "찾기", lang=lang)
    p.add_argument("path", metavar="FILE", help="document to search" if en else "찾을 문서")
    p.add_argument("query", metavar="QUERY" if en else "찾을말", help="search text" if en else "찾을 말")
    p.add_argument("--regex", action="store_true", help="treat query as regex" if en else "말을 정규식으로 해석")
    p.add_argument("--scope", metavar="ADDR" if en else "주소",
                   help="search only within this address (e.g. t3)" if en else "이 주소 안에서만 찾기 (예: t3)")
    p.add_argument("--limit", type=int, metavar="N" if en else "개수",
                   help="maximum matches to show" if en else "보여 줄 최대 개수")
    _common(p, source=True, lang=lang)

    p = _verb(sub, "edit", "edit draft" if en else "고치기", lang=lang)
    p.add_argument("path", metavar="FILE", help="document to edit" if en else "고칠 문서")
    p.add_argument("--op", action="append", default=[], metavar="JSON",
                   help="one operation object (repeatable)" if en else "작업 하나 (여러 번 쓸 수 있음, 아래 예 참고)")
    p.add_argument("--ops-file", metavar="FILE" if en else "파일",
                   help="JSON file of operations (- for stdin)" if en else "작업 목록 JSON 파일 (파일 대신 -를 쓰면 표준 입력)")
    p.add_argument("--base", metavar="REV", help=argparse.SUPPRESS)
    p.add_argument("-o", "--out", metavar="OUT",
                   help="write edited result directly to a new file" if en else "고친 결과를 이 새 파일로 바로 저장")
    p.add_argument("--force", action="store_true",
                   help="overwrite OUT if it exists (previous copy kept in history)" if en
                   else "OUT이 있으면 덮어씀 (이전 내용은 저장 기록에 보관)")
    _common(p, lang=lang)

    p = _verb(sub, "fill", "fill form" if en else "양식 채우기", lang=lang)
    p.add_argument("path", metavar="FILE", help="form to fill" if en else "채울 양식")
    p.add_argument("--set", action="append", default=[], metavar="KEY=VAL" if en else "칸=값",
                   help="seat name and value (repeatable; names shown by open)" if en
                   else "채울 칸과 값 (여러 번 쓸 수 있음). 칸 이름은 open에 나옴")
    p.add_argument("--values", metavar="FILE" if en else "파일",
                   help="JSON object mapping seat names to values (- for stdin)" if en
                   else "칸 이름과 값을 짝지은 JSON 파일 (파일 대신 -를 쓰면 표준 입력)")
    p.add_argument("--base", metavar="REV", help=argparse.SUPPRESS)
    p.add_argument("-o", "--out", metavar="OUT",
                   help="write filled result directly to a new file" if en else "채운 결과를 이 새 파일로 바로 저장")
    p.add_argument("--force", action="store_true",
                   help="overwrite OUT if it exists (previous copy kept in history)" if en
                   else "OUT이 있으면 덮어씀 (이전 내용은 저장 기록에 보관)")
    _common(p, lang=lang)

    p = _verb(sub, "new", "new document" if en else "새 문서", lang=lang)
    p.add_argument("markdown", metavar="CONTENT.md" if en else "내용.md",
                   help="Markdown input file (- for stdin)" if en else "마크다운 파일 (파일 대신 -를 쓰면 표준 입력)")
    p.add_argument("--form", metavar="FORM" if en else "양식",
                   help="template form for the new document" if en else "새 문서 작성에 사용할 양식")
    p.add_argument("--dialect", choices=("commonmark", "report"),
                   help="Markdown dialect: commonmark (default) or report" if en
                   else "마크다운 문법: commonmark(기본값, 표와 목록) 또는 report(□/○ 기호, 번호가 붙은 제목)")
    p.add_argument("--name", metavar="NAME" if en else "이름",
                   help="draft name shown in changes" if en else "초안 이름 (changes 목록에 보임)")
    p.add_argument("-o", "--out", metavar="OUT",
                   help="write created document directly to a new file" if en else "만든 문서를 이 새 파일로 바로 저장")
    p.add_argument("--force", action="store_true",
                   help="overwrite OUT if it exists (previous copy kept in history)" if en
                   else "OUT이 있으면 덮어씀 (이전 내용은 저장 기록에 보관)")
    _common(p, lang=lang)

    p = _verb(sub, "preview", "page preview" if en else "쪽 미리보기", lang=lang)
    p.add_argument("path", metavar="FILE", help="document to preview" if en else "볼 문서")
    p.add_argument("--page", type=int, action="append", metavar="PAGE" if en else "쪽",
                   help="page number to render (repeatable)" if en else "볼 쪽 (여러 번 쓸 수 있음)")
    p.add_argument("--changed", action="store_true",
                   help="render only pages changed in draft" if en else "초안에서 바뀐 쪽만")
    p.add_argument("--scale", type=float, metavar="SCALE" if en else "배율",
                   help="image scale factor (default: 1.0)" if en else "그림 배율 (기본 1.0)")
    _common(p, source=True, lang=lang)

    p = _verb(sub, "check", "check document" if en else "점검", lang=lang)
    p.add_argument("path", metavar="FILE", help="document to check" if en else "점검할 문서")
    p.add_argument("--against", metavar="ORIG" if en else "원본",
                   help="compare against original to detect protected fact changes" if en
                   else "이 문서와 비교해 숫자·사실이 바뀌었는지 보기")
    p.add_argument("--pack", choices=("gongmun", "minwon", "hr", "grant"),
                   help="document-type rule pack" if en else "문서 종류별 규칙 (공문, 민원, 인사, 지원사업)")
    p.add_argument("--only", action="append", choices=("style", "layout", "fonts", "guard"),
                   help="run only this check (repeatable)" if en else "이 점검만 (여러 번 쓸 수 있음)")
    _common(p, source=True, lang=lang)

    p = _verb(sub, "save", "save draft" if en else "초안 저장", lang=lang)
    p.add_argument("path", metavar="FILE", help="document with a draft" if en else "초안이 있는 문서")
    p.add_argument("--to", metavar="PATH" if en else "경로",
                   help="save to another path (format follows extension)" if en else "다른 이름으로 저장 (형식은 확장자를 따름)")
    p.add_argument("--force", action="store_true",
                   help="overwrite without prompting (previous copy kept in history)" if en
                   else "있는 파일을 묻지 않고 덮어씀 (이전 내용은 저장 기록에 남음)")
    _common(p, lang=lang)

    p = _verb(sub, "changes", "drafts and history" if en else "초안과 저장 기록", lang=lang)
    p.add_argument("action", nargs="?", default="list",
                   choices=("list", "show", "discard", "clean"), metavar="list|show|discard|clean",
                   help="list (default), show, discard, or clean" if en
                   else "list(기본): 초안 목록, show: 한 문서의 기록, discard: 초안 버리기, "
                        "clean: 오래된 초안·미리보기·저장 기록 지우기")
    p.add_argument("path", nargs="?", metavar="FILE", help="document (show, discard)" if en else "문서 (show, discard)")
    p.add_argument("--id", help=argparse.SUPPRESS)
    p.add_argument("--older-than", type=int, metavar="DAYS" if en else "일", default=RETENTION_DAYS,
                   help=f"clean: remove entries older than N days (default: {RETENTION_DAYS})" if en
                   else f"clean: 이 날수보다 오래된 것만 지움 (기본 {RETENTION_DAYS}일)")
    p.add_argument("--all", action="store_true",
                   help="clean: also remove unsaved drafts" if en else "clean: 저장 안 한 초안까지 모두 지움")
    p.add_argument("--yes", action="store_true", help="clean: do not prompt" if en else "clean: 묻지 않고 지움")
    _common(p, lang=lang)

    p = _verb(sub, "undo", "undo last save" if en else "마지막 저장 되돌리기", lang=lang)
    p.add_argument("path", metavar="FILE", help="file to revert" if en else "되돌릴 파일")
    _common(p, lang=lang)

    p = _verb(sub, "convert", "convert format" if en else "형식 바꾸기", lang=lang)
    p.add_argument("path", metavar="FILE", help="source document" if en else "바꿀 문서")
    p.add_argument("--to", required=True, choices=("hwpx", "hwp", "pdf", "png", "md", "docx"),
                   help="target format" if en else "만들 형식")
    p.add_argument("-o", "--out", required=True, metavar="OUT", help="output file" if en else "만들 파일")
    p.add_argument("--force", action="store_true",
                   help="overwrite OUT if it exists (previous copy kept in history)" if en
                   else "OUT이 있으면 덮어씀 (이전 내용은 저장 기록에 보관)")
    _common(p, lang=lang)

    p = _verb(sub, "guide", "writing guide" if en else "작성 안내", lang=lang)
    p.add_argument("topic", nargs="?", metavar="TOPIC" if en else "주제",
                   help="gongmun, report, forms, layout, writing, workflow")
    _common(p, lang=lang)
    return root


class _Usage(Exception):
    """A wrong command line: one line of what, one line of what to type."""

    def __init__(self, message: str, hint: str | None = None):
        super().__init__(message)
        self.hint = hint


def _read_text_arg(value: str) -> str:
    if value == "-":
        return sys.stdin.read()
    try:
        return Path(value).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise _Usage(f"입력 파일을 읽을 수 없습니다({value}, {exc.strerror or exc}).",
                     "파일 이름과 경로를 확인하세요.") from exc


def _ops(args) -> list:
    ops: list = []
    if args.ops_file:
        try:
            payload = json.loads(_read_text_arg(args.ops_file))
        except ValueError as exc:
            raise _Usage(f"--ops-file로 지정한 입력의 문법이 맞지 않습니다({exc}).",
                         "오류에 나온 위치에서 작업 목록의 JSON 문법을 고치세요.") from exc
        payload = payload.get("ops", payload) if isinstance(payload, dict) else payload
        if not isinstance(payload, list):
            raise _Usage("--ops-file로 지정한 작업 목록의 형식이 맞지 않습니다.",
                         '작업을 [{"op": "set", ...}, ...]처럼 대괄호로 묶어 주세요.')
        ops.extend(payload)
    for index, text in enumerate(args.op):
        try:
            ops.append(json.loads(text))
        except ValueError as exc:
            raise _Usage(f"--op로 입력한 {index + 1}번째 작업의 문법이 맞지 않습니다({exc}).",
                         """예: --op '{"op":"set","at":"p1","text":"제목"}'""") from exc
    if not ops:
        raise _Usage("고칠 내용을 지정하지 않았습니다.",
                     """--op '{"op":"set","at":"p1","text":"…"}' 또는 --ops-file 파일로 고칠 내용을 지정하세요.""")
    return ops


def _values(args) -> dict:
    values: dict = {}
    if args.values:
        try:
            loaded = json.loads(_read_text_arg(args.values))
        except ValueError as exc:
            raise _Usage(f"--values로 지정한 입력의 문법이 맞지 않습니다({exc}).",
                         '칸과 값을 {"성명": "홍길동"}처럼 적으세요.') from exc
        if not isinstance(loaded, dict):
            raise _Usage("--values로 지정한 입력의 형식이 맞지 않습니다.",
                         '칸과 값을 {"성명": "홍길동"}처럼 적으세요.')
        values.update(loaded)
    for item in args.set:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise _Usage(f"--set 뒤의 값이 칸=값 형식에 맞지 않습니다({item}).",
                         "예: --set 성명=홍길동")
        values[key.strip()] = value
    if not values:
        raise _Usage("채울 값이 없습니다.", "--set 성명=홍길동처럼 칸 이름과 값을 입력하세요.")
    return values


def request_for(args) -> tuple[str, dict]:
    """The tool name and typed request this argv means."""
    v = args.verb
    if v in ("open", "outline"):
        return "open", {"path": args.path}
    if v == "read":
        req = {"path": args.path}
        if args.at: req["at"] = args.at
        if args.cursor: req["cursor"] = args.cursor
        if args.max_chars: req["max_chars"] = args.max_chars
        if args.runs: req["with_runs"] = True
        return "read", req
    if v == "find":
        req = {"path": args.path, "query": args.query}
        if args.regex: req["regex"] = True
        if args.scope: req["scope"] = args.scope
        if args.limit: req["limit"] = args.limit
        return "find", req
    if v == "edit":
        req = {"path": args.path, "ops": _ops(args)}
        if args.base: req["base"] = args.base
        return "edit", req
    if v == "fill":
        req = {"path": args.path, "values": _values(args)}
        if args.base: req["base"] = args.base
        return "fill", req
    if v == "new":
        req = {"markdown": _read_text_arg(args.markdown)}
        if args.markdown != "-":
            req["base_dir"] = str(Path(args.markdown).resolve().parent)
        if args.form: req["form"] = args.form
        if args.dialect: req["dialect"] = args.dialect
        if args.name: req["name"] = args.name
        return "new", req
    if v == "preview":
        req = {"path": args.path}
        if args.changed: req["pages"] = "changed"
        elif args.page: req["pages"] = args.page
        if args.scale: req["scale"] = args.scale
        return "preview", req
    if v == "check":
        req = {"path": args.path}
        if args.against: req["against"] = args.against
        if args.pack: req["pack"] = args.pack
        if args.only: req["only"] = args.only
        return "check", req
    if v == "save":
        req = {"path": args.path}
        if args.to is not None: req["to"] = args.to  # '' is refused, not dropped
        return "save", req
    if v == "changes":
        req: dict = {"action": "show" if args.path and args.action == "list" else args.action}
        if args.path: req["path"] = args.path
        if args.id: req["id"] = args.id
        return "changes", req
    if v == "guide":
        return "guide", ({"topic": args.topic} if args.topic else {})
    raise _Usage(f"지원하지 않는 명령입니다({v}).", "명령 목록: rigorloom --help")


# --------------------------------------------------------------------------
# running and printing
# --------------------------------------------------------------------------

def _context(args) -> Context:
    def ask(question: str, detail: dict) -> bool | None:
        if not (is_console(sys.stdin) and is_console(sys.stderr)):
            return None
        # The question first, then what the person needs to answer it, then y/N.
        lines = save_question(question, detail, shown=shown)
        sys.stderr.write(safe_text(lines[0] + " [y/N]\n" + "\n".join("  " + x for x in lines[1:])) + "\n")
        return confirm("", prompt="> ")
    return Context(client="cli", roots=None, source=getattr(args, "source", "disk"),
                   ask=ask, force=bool(getattr(args, "force", False)))


def _emit(term: Term, args, verb: str, envelope: dict) -> int:
    if envelope["ok"]:
        code = EXIT_OK
        if verb == "check" and envelope["result"].get("pass") is not True:
            code = EXIT_REFUSED
    else:
        code = ERROR_EXIT.get(envelope["error"]["code"], EXIT_INTERNAL)
    if args.json:
        payload = {"ok": envelope["ok"], "command": verb}
        payload["result" if envelope["ok"] else "error"] = (
            envelope["result"] if envelope["ok"] else envelope["error"])
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return code
    if envelope["ok"]:
        tool = _TOOL_OF.get(verb, verb)
        show = SHOW.get(tool)
        if show is not None:
            show(term, envelope["result"])
        else:
            term.line(render_text(get(tool), envelope["result"]))
        return code
    err = envelope["error"]
    message, hint = person_error(err, getattr(args, "path", None))
    sys.stderr.write(f"{safe_text(message)}\n")
    if hint:
        sys.stderr.write(f"  {safe_text(hint)}\n")
    if err.get("candidates") and err.get("code") != "person_only_seat" and not (
            len(err["candidates"]) == 1 and str(err["candidates"][0]) in (hint or "")):
        sys.stderr.write("  후보: " + candidates_line(err["candidates"]) + "\n")
    if getattr(args, "debug", False):
        if message != err["message"]:
            sys.stderr.write(f"  ({safe_text(err['message'])})\n")
        if err.get("data"):
            sys.stderr.write(json.dumps(err["data"], ensure_ascii=False, indent=2) + "\n")
    return code


def _draft_note(ctx: Context, path: str) -> str | None:
    """One line when a person reads the file while a draft holds unsaved work."""
    try:
        ref = rt_toolset.resolve(ctx, path)
        if ref.source is None:
            return None
        draft = ctx.drafts.input_for(ref, use_draft=False).draft or {}
    except (ToolError, OSError):
        return None
    if draft.get("sourceChanged"):
        return ("초안을 만든 뒤 파일이 바뀌었습니다. 초안을 버리려면: "
                f'rigorloom changes discard "{path}"')
    if draft.get("unsaved"):
        return (f"저장 안 한 초안({draft.get('revision')}판)이 있습니다. 지금 본 것은 파일입니다. "
                "초안을 보려면 --source draft를 붙이세요.")
    return None


_TOOL_OF = {"outline": "open", "convert": "save"}


def _save_after(ctx: Context, args, path: str) -> dict:
    """``-o OUT`` on edit/fill/new: stage in a private draft, save to OUT, and
    drop that draft; the shared draft of the same file is never touched."""
    req = {"path": path, "to": args.out}
    envelope = call(ctx, "save", req)
    try:
        ref = rt_toolset.resolve(ctx, path)
    except ToolError:
        return envelope
    if envelope["ok"]:
        ctx.drafts.remove(ref)
    else:
        # Not saved: keep the edited copy so the work is not lost.
        head = ctx.drafts.load(ref) or {}
        if head.get("head"):
            kept = ctx.drafts.dir_for(ref) / head["head"]["file"]
            envelope["error"].setdefault("data", {})["kept"] = str(kept)
            envelope["error"]["hint"] = ((envelope["error"].get("hint") or "")
                                         + f" 고친 내용은 {kept}에 남겨 두었습니다.").strip()
    return envelope


def _undo(term: Term, args) -> int:
    try:
        target = canonical(args.path)
        # Say "nothing to undo" before asking, not after the person said yes.
        entry = rt_commit.undoable(target)
    except PathRefused as exc:
        return _emit(term, args, "undo", {"ok": False, "error": ToolError(
            exc.code, exc.message, at=exc.path).to_dict()})
    except OSError as exc:
        return _emit(term, args, "undo", {"ok": False, "error": ToolError(
            "internal", "파일을 읽지 못해 되돌리지 않았습니다.",
            hint=safe_text(exc.strerror or type(exc).__name__), at=str(args.path)).to_dict()})
    except ToolError as exc:
        return _emit(term, args, "undo", {"ok": False, "error": exc.to_dict()})
    name = shown(str(target))
    if entry.get("oldSha256") is None:
        sys.stderr.write(f"{name} 파일은 Rigorloom이 새로 만든 파일입니다. "
                         "되돌리면 파일을 저장 기록에 보관하고 현재 경로에서 삭제합니다.\n")
    when = (entry.get("at") or "").replace("T", " ").replace("Z", " UTC")
    hidden = invisible_in(str(target))
    if hidden:
        sys.stderr.write(f"파일 이름에 보이지 않는 문자가 있습니다: {', '.join(hidden)}\n")
    answer = confirm(f'"{name}" 파일을 마지막 저장({when}) 전으로 되돌릴까요?')
    if answer is None:
        envelope = {"ok": False, "error": ToolError(
            "needs_person", "되돌리기는 터미널에서 직접 확인해야 합니다.",
            hint=undo_line(str(target), shown=shown)).to_dict()}
    elif not answer:
        envelope = {"ok": False, "error": ToolError(
            "declined_by_person", "되돌리지 않았습니다.").to_dict()}
    else:
        try:
            envelope = {"ok": True, "result": rt_commit.undo(
                target, by="cli", expect=rt_commit.entry_id(entry))}
        except ToolError as exc:
            envelope = {"ok": False, "error": exc.to_dict()}
        except OSError as exc:
            envelope = {"ok": False, "error": ToolError(
                "internal", "파일을 읽거나 옮기지 못해 되돌리지 않았습니다.",
                hint=safe_text(exc.strerror or type(exc).__name__), at=str(target)).to_dict()}
    if envelope["ok"] and not args.json:
        r = envelope["result"]
        term.line(f"되돌렸습니다: {shown(r['target'])}" if not r["removed"]
                  else f"새로 만들었던 파일을 치웠습니다: {shown(r['target'])} (저장 기록에 보관)")
        return EXIT_OK
    return _emit(term, args, "undo", envelope)


def _convert(term: Term, args) -> int:
    suffix = Path(args.out).suffix.lower().lstrip(".")
    if suffix != args.to:
        raise _Usage(f"--to {args.to}와 저장할 파일의 확장자(.{suffix or '없음'})가 다릅니다.",
                     f"예: rigorloom convert {Path(args.path).name} --to {args.to} "
                     f"-o {Path(args.out).stem or '결과'}.{args.to}")
    if Path(args.path).suffix.lower().lstrip(".") == args.to:
        raise _Usage(f"원래 문서도 .{args.to} 형식입니다.",
                     f'초안을 다른 이름으로 저장하려면: rigorloom save "{args.path}" --to "{args.out}"')
    ctx = _context(args)
    ctx.create_only = not args.force
    envelope = call(ctx, "save", {"path": args.path, "to": args.out})
    # Converting a file with no draft: save treats a format change as an export.
    return _emit(term, args, "convert", envelope)


def _discard(term: Term, args) -> int:
    ctx = _context(args)
    try:
        ref = rt_toolset.resolve(ctx, args.path)
        envelope = {"ok": True, "result": ctx.drafts.discard(ref)}
    except ToolError as exc:
        envelope = {"ok": False, "error": exc.to_dict()}
    if envelope["ok"] and not args.json:
        term.line(f"초안을 버렸습니다: {shown(args.path)}")
        term.line(term.dim(f"버린 초안은 여기 보관합니다: {envelope['result']['keptAt']}"))
        return EXIT_OK
    return _emit(term, args, "changes", envelope)


#: What ``changes clean`` looks in: only folders Rigorloom made inside its
#: state directory, never the directory itself (RIGORLOOM_HOME may point anywhere).
STATE_PARTS = ("drafts", "drafts-discarded", "previews", "exports", "history")
#: The state directory's retention limit: ``changes clean`` removes what has
#: not changed for this many days, except drafts with unsaved work.
RETENTION_DAYS = 30


def _newest_mtime(path: Path) -> float:
    newest = path.lstat().st_mtime
    if path.is_dir() and not path.is_symlink():
        for child in path.rglob("*"):
            try:
                newest = max(newest, child.lstat().st_mtime)
            except OSError:
                continue
    return newest


def _has_unsaved_work(folder: Path) -> bool:
    try:
        record = json.loads((folder / "draft.json").read_text(encoding="utf-8"))
        head = record.get("head") or {}
        return bool(head) and head.get("sha256") != (record.get("source") or {}).get("sha256")
    except (OSError, ValueError, AttributeError):
        return True  # cannot tell: keep it


def _clean_plan(home: Path, older_than: int, everything: bool) -> tuple[list[Path], int]:
    """(entries to remove, unsaved drafts kept). Entries are children of STATE_PARTS."""
    import time
    if everything:
        return [home / part for part in STATE_PARTS if (home / part).exists()], 0
    cutoff = time.time() - older_than * 86400
    remove, kept = [], 0
    for part in STATE_PARTS:
        root = home / part
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            try:
                if _newest_mtime(entry) >= cutoff:
                    continue
            except OSError:
                continue
            if part == "drafts" and _has_unsaved_work(entry):
                kept += 1
                continue
            remove.append(entry)
    return remove, kept


def _clean(term: Term, args) -> int:
    import shutil
    if args.older_than < 0:
        raise _Usage("--older-than에 0 이상의 일수를 입력하세요.", "예: --older-than 30")
    home = state_home()
    if any((home / part).exists() for part in STATE_PARTS) and \
            not (home / STATE_MARKER).exists():
        return _emit(term, args, "changes", {"ok": False, "error": ToolError(
            "invalid_params", f"Rigorloom 상태 폴더가 아닌 것 같아 지우지 않았습니다({home}).",
            hint="RIGORLOOM_HOME이 가리키는 폴더를 확인하세요.").to_dict()})
    remove, kept = _clean_plan(home, args.older_than, args.all)
    scope = "모두" if args.all else f"{args.older_than}일 넘게 쓰지 않은 것"
    if not remove:
        if args.json:
            return _emit(term, args, "changes", {"ok": True, "result": {
                "action": "clean", "removed": [], "keptUnsaved": kept}})
        term.line(f"지울 것이 없습니다 ({scope})."
                  + (f" 저장 안 한 초안 {kept}개는 남겼습니다." if kept else ""))
        return EXIT_OK
    if not args.yes:
        sys.stderr.write(f"  위치: {home}\n  지울 항목: {len(remove)}개 ({scope})\n"
                         "  지운 저장 기록은 undo로 되돌릴 수 없습니다.\n")
        answer = confirm("초안, 미리보기, 저장 기록을 지울까요?")
        if answer is not True:
            code = "declined_by_person" if answer is False else "needs_person"
            return _emit(term, args, "changes", {"ok": False, "error": ToolError(
                code, "아무것도 지우지 않았습니다.",
                hint="묻지 않고 지우려면 같은 명령에 --yes를 붙이세요." if answer is None else None,
            ).to_dict()})
    for entry in remove:
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    if args.json:
        return _emit(term, args, "changes", {"ok": True, "result": {
            "action": "clean", "removed": [str(p) for p in remove], "keptUnsaved": kept}})
    term.line(f"{len(remove)}개를 지웠습니다 ({scope}). 위치: {home}"
              + (f"\n저장 안 한 초안 {kept}개는 남겼습니다. 모두 지우려면 --all" if kept else ""))
    return EXIT_OK


def main(argv: list[str]) -> int:
    if argv[:1] == ["mcp"]:
        # stdio belongs to the protocol: no reconfiguring, no human output.
        try:
            from . import rt_mcp
        except ImportError:
            import rt_mcp
        return rt_mcp.main(argv[1:])
    try:
        return _main(argv)
    except BrokenPipeError:
        # `rigorloom read big.hwpx | head`: the reader left; that is not an error.
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
        except (OSError, ValueError):
            pass
        return EXIT_OK


def _usage(exc: "_Usage", argv: list[str]) -> int:
    hint = exc.hint or f"도움말: rigorloom {argv[0] if argv else ''} --help"
    if "--json" in argv:
        sys.stdout.write(json.dumps({"ok": False, "command": argv[0] if argv else None,
                                     "error": {"code": "invalid_params",
                                               "message": safe_text(str(exc)),
                                               "hint": safe_text(hint), "retryable": False}},
                                    ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stderr.write(f"{safe_text(str(exc))}\n  {safe_text(hint)}\n")
    return EXIT_USAGE


def _workflow_help(lang: str = "ko") -> str:
    if lang == "en":
        lines = [
            "usage: rigorloom workflow [--engine-root DIR] <subcommand> [args ...]",
            "",
            "Run Rigorloom checkout workflow scripts through the unified CLI.",
            "",
            "subcommands:",
        ]
        for name, (_, _, desc_en) in WORKFLOW_SCRIPTS.items():
            lines.append(f"  {name:<14} {desc_en}")
        lines += [
            "",
            "options:",
            "  --engine-root DIR  path to a Rigorloom checkout (auto-detected when run from one)",
            "  --lang en|ko       help language (env: RIGORLOOM_LANG)",
            "  -h, --help         show this help message and exit",
            "",
            "Examples:",
            "  rigorloom workflow modules write-enabled --all",
            "  rigorloom workflow bootstrap",
            "  rigorloom workflow new-report --help",
            "  rigorloom workflow pipeline resume ~/.rigorloom/workspaces/report-demo",
        ]
        return "\n".join(lines) + "\n"
    lines = [
        "사용법: rigorloom workflow [--engine-root DIR] <하위명령> [인자 ...]",
        "",
        "체크아웃 워크플로 스크립트를 rigorloom 명령으로 실행합니다.",
        "",
        "하위 명령:",
    ]
    for name, (_, desc_ko, _) in WORKFLOW_SCRIPTS.items():
        lines.append(f"  {name:<14} {desc_ko}")
    lines += [
        "",
        "옵션:",
        "  --engine-root DIR  Rigorloom 체크아웃 경로 (체크아웃 안에서는 자동 감지)",
        "  --lang en|ko       도움말 언어 (환경변수 RIGORLOOM_LANG)",
        "  -h, --help         이 도움말",
        "",
        "예:",
        "  rigorloom workflow modules write-enabled --all",
        "  rigorloom workflow bootstrap",
        "  rigorloom workflow new-report --help",
        "  rigorloom workflow pipeline resume ~/.rigorloom/workspaces/report-demo",
    ]
    return "\n".join(lines) + "\n"


def _is_checkout_root(path: Path) -> bool:
    return (path / "pipeline" / "scripts" / "module_registry.py").is_file() \
        and (path / "scripts" / "bootstrap.py").is_file()


def _find_checkout_root(explicit: str | None) -> Path | None:
    if explicit:
        cand = Path(explicit).expanduser().resolve()
        return cand if _is_checkout_root(cand) else None
    here_root = Path(__file__).resolve().parents[2]
    if _is_checkout_root(here_root):
        return here_root
    cwd = Path.cwd().resolve()
    if _is_checkout_root(cwd):
        return cwd
    return None


def _run_workflow(argv: list[str], lang: str) -> int:
    # argv is everything after "workflow"
    engine_root: str | None = None
    json_out = False
    rest: list[str] = []
    subcmd: str | None = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if subcmd is None:
            if tok in ("-h", "--help"):
                sys.stdout.write(_workflow_help(lang))
                return EXIT_OK
            if tok == "--json":
                json_out = True
                i += 1
                continue
            if tok == "--engine-root" and i + 1 < len(argv):
                engine_root = argv[i + 1]
                i += 2
                continue
            if tok.startswith("--engine-root="):
                engine_root = tok.split("=", 1)[1]
                i += 1
                continue
            if tok.startswith("-"):
                msg = (f"Unknown option for workflow: {tok}" if lang == "en"
                       else f"알 수 없는 workflow 옵션입니다: {tok}")
                hint = ("Run: rigorloom workflow --help" if lang == "en"
                        else "도움말: rigorloom workflow --help")
                return _usage(_Usage(msg, hint), ["workflow", *argv])
            subcmd = tok
            rest = argv[i + 1:]
            break
        i += 1

    if subcmd is None:
        sys.stdout.write(_workflow_help(lang))
        return EXIT_OK

    if subcmd not in WORKFLOW_SCRIPTS:
        msg = (f"Unknown workflow subcommand: {subcmd}" if lang == "en"
               else f"알 수 없는 workflow 하위 명령입니다: {subcmd}")
        hint = ("Available: modules, bootstrap, new-report, pipeline (rigorloom workflow --help)" if lang == "en"
                else "사용 가능: modules, bootstrap, new-report, pipeline (rigorloom workflow --help)")
        return _usage(_Usage(msg, hint), ["workflow", *argv])

    rel_script, desc_ko, desc_en = WORKFLOW_SCRIPTS[subcmd]
    wants_sub_help = any(t in ("-h", "--help") for t in rest[:rest.index("--")] if "--" in rest) \
        if "--" in rest else any(t in ("-h", "--help") for t in rest)
    checkout = _find_checkout_root(engine_root)
    if checkout is None:
        if wants_sub_help:
            desc = desc_en if lang == "en" else desc_ko
            note = (
                "This workflow command delegates to a checkout script and requires a Rigorloom source checkout.\n"
                "Next steps:\n"
                "  git clone https://github.com/pantagram1031/rigorloom.git && cd rigorloom\n"
                "  # or pass --engine-root /path/to/rigorloom"
                if lang == "en" else
                "이 명령은 소스 체크아웃 스크립트에 위임하며 Rigorloom 체크아웃이 필요합니다.\n"
                "다음 단계:\n"
                "  git clone https://github.com/pantagram1031/rigorloom.git && cd rigorloom\n"
                "  # 또는 --engine-root /path/to/rigorloom 지정"
            )
            sys.stdout.write(f"usage: rigorloom workflow {subcmd} [args ...]\n\n{desc}\n\n{note}\n")
            return EXIT_OK
        msg = (
            f"rigorloom workflow {subcmd} requires a Rigorloom source checkout (wheel-only install detected)."
            if lang == "en" else
            f"rigorloom workflow {subcmd} 명령은 Rigorloom 소스 체크아웃이 필요합니다 (휠 단독 설치)."
        )
        hint = (
            "Next steps: clone https://github.com/pantagram1031/rigorloom and run from the checkout, "
            "or pass --engine-root /path/to/rigorloom."
            if lang == "en" else
            "다음 단계: https://github.com/pantagram1031/rigorloom 을 클론해 체크아웃에서 실행하거나 "
            "--engine-root /path/to/rigorloom 을 지정하세요."
        )
        if json_out or "--json" in rest:
            sys.stdout.write(json.dumps({
                "ok": False,
                "command": f"workflow {subcmd}",
                "error": {
                    "code": "checkout_required",
                    "message": msg,
                    "hint": hint,
                    "script": rel_script,
                },
            }, ensure_ascii=False, indent=2) + "\n")
        else:
            sys.stderr.write(f"{msg}\n  {hint}\n")
        return EXIT_REFUSED

    script = checkout / rel_script
    if not script.is_file():
        msg = (
            f"workflow script not found in checkout: {rel_script}"
            if lang == "en" else
            f"체크아웃에서 워크플로 스크립트를 찾을 수 없습니다: {rel_script}"
        )
        hint = (
            "Ensure distribution modules are present or enable them with: rigorloom workflow modules write-enabled --all"
            if lang == "en" else
            "배포 모듈이 있는지 확인하고 rigorloom workflow modules write-enabled --all 로 활성화하세요."
        )
        if json_out or "--json" in rest:
            sys.stdout.write(json.dumps({
                "ok": False,
                "command": f"workflow {subcmd}",
                "error": {"code": "script_not_found", "message": msg, "hint": hint, "script": rel_script},
            }, ensure_ascii=False, indent=2) + "\n")
        else:
            sys.stderr.write(f"{msg}\n  {hint}\n")
        return EXIT_REFUSED

    completed = subprocess.run([sys.executable, str(script), *rest])
    return completed.returncode


def _main(argv: list[str]) -> int:
    prepare_stdio()
    argv, lang, lang_err = resolve_lang(argv)
    if lang_err:
        hint = "Use --lang en or --lang ko (or RIGORLOOM_LANG=en|ko)" if lang == "en" \
            else "--lang en 또는 --lang ko (또는 RIGORLOOM_LANG=en|ko)를 사용하세요."
        return _usage(_Usage(lang_err, hint), argv)
    if wants_product_help(argv):
        sys.stdout.write(help_text(lang))
        return EXIT_OK
    if argv[:1] == ["workflow"]:
        return _run_workflow(argv[1:], lang)
    if argv and not argv[0].startswith("-") and argv[0] not in PRODUCT_VERBS:
        return _usage(_unknown(argv[0], lang), argv)
    if argv[:1] == ["changes"] and len(argv) > 1 and not argv[1].startswith("-") \
            and argv[1] not in ("list", "show", "discard", "clean"):
        argv = ["changes", "show", *argv[1:]]  # `changes FILE`, as --help shows it
    parser = _parser(lang)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # --help
        return int(exc.code or 0) and EXIT_USAGE
    except _Usage as exc:
        return _usage(exc, argv)
    if getattr(args, "out", None) == "" or (args.verb == "save" and args.to == ""):
        # An empty name must not quietly mean "the source" (review re-check F6).
        return _usage(_Usage("저장할 경로가 비어 있습니다.",
                             "보고서.hwpx처럼 파일 이름을 포함한 경로를 입력하세요."), argv)
    term = Term.detect(getattr(args, "color", "auto"))
    if getattr(args, "debug", False):
        os.environ["RIGORLOOM_DEBUG"] = "1"
    try:
        if args.verb == "undo":
            return _undo(term, args)
        if args.verb == "convert":
            return _convert(term, args)
        if args.verb == "changes" and args.action == "clean":
            return _clean(term, args)
        if args.verb == "changes" and args.action == "discard":
            if not args.path:
                raise _Usage("어느 초안을 버릴지 지정하지 않았습니다.",
                             "예: rigorloom changes discard 보고서.hwpx")
            return _discard(term, args)
        tool, req = request_for(args)
    except _Usage as exc:
        return _usage(exc, argv)
    ctx = _context(args)
    out = getattr(args, "out", None)
    if out and not getattr(args, "force", False):
        ctx.create_only = True
        # -o names a file to create; replacing one takes --force (the old
        # bytes still go to history first).
        try:
            exists = canonical(out).exists()
        except PathRefused as exc:
            return _emit(term, args, args.verb, {"ok": False, "error": ToolError(
                exc.code, exc.message, at=exc.path).to_dict()})
        if exists:
            return _emit(term, args, args.verb, {"ok": False, "error": ToolError(
                "target_exists", f"저장하려는 이름의 파일이나 폴더가 이미 있습니다({out}).",
                hint="덮어쓰려면 --force를 붙이세요. 이전 내용은 저장 기록에 남습니다. undo로 되돌릴 수 있습니다.",
                at=out).to_dict()})
    if out and tool in ("edit", "fill", "new"):
        import secrets
        ctx.draft_scope = "cli-" + secrets.token_hex(4)
    if tool in ("edit", "fill") and "base" not in req:
        # A person on the CLI edits what is there now; staleness protects
        # agents that read earlier, not a person typing one command.
        ctx_read = Context(client="cli", source="draft", _drafts=ctx.drafts,
                           draft_scope=ctx.draft_scope)
        try:
            ref = rt_toolset.resolve(ctx_read, req["path"])
            req["base"] = ctx_read.drafts.input_for(ref).rev
        except ToolError as exc:
            return _emit(term, args, args.verb, {"ok": False, "error": exc.to_dict()})
    envelope = call(ctx, tool, req)
    if envelope["ok"] and out and tool in ("edit", "fill", "new"):
        envelope = _save_after(ctx, args, envelope["result"]["path"])
        return _emit(term, args, "save", envelope)
    code = _emit(term, args, args.verb, envelope)
    if envelope["ok"] and not args.json and getattr(args, "source", None) == "disk" \
            and tool in ("read", "find", "check", "preview"):
        note = _draft_note(ctx, req["path"])
        if note:
            sys.stderr.write(term.style(note, "yellow") + "\n"
                             if Term.detect(args.color, sys.stderr).color else note + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

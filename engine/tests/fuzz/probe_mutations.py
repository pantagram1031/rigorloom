#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic mutation probe for rigorloom parsers to populate fuzz_corpus and xfail manifest."""
from __future__ import annotations

import hashlib
import io
import json
import random
import sys
import tempfile
import zipfile
from pathlib import Path

FUZZ_DIR = Path(__file__).resolve().parent
if str(FUZZ_DIR) not in sys.path:
    sys.path.insert(0, str(FUZZ_DIR))

from helpers import CORPUS_DIR, MANIFEST_PATH, PARSER_TARGETS, ContractViolation, run_target  # noqa: E402


def _make_minimal_hwpx() -> bytes:
    header = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head" version="1.4" secCnt="1">'
        "<hh:refList>"
        '<hh:fontfaces itemCnt="1"><hh:fontface lang="HANGUL" fontCnt="1">'
        '<hh:font id="0" face="Liberation Serif" type="TTF" isEmbedded="0"/>'
        "</hh:fontface></hh:fontfaces>"
        '<hh:charProperties itemCnt="1">'
        '<hh:charPr id="0" height="1000" textColor="#000000">'
        '<hh:fontRef hangul="0" latin="0" hanja="0" japanese="0" other="0" symbol="0" user="0"/>'
        "</hh:charPr></hh:charProperties>"
        '<hh:paraProperties itemCnt="1"><hh:paraPr id="0"/></hh:paraProperties>'
        '<hh:styles itemCnt="1"><hh:style id="0" type="PARA" name="Normal" paraPrIDRef="0" charPrIDRef="0"/></hh:styles>'
        "</hh:refList></hh:head>"
    )
    section = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
        'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">'
        '<hp:p id="1" paraPrIDRef="0" styleIDRef="0">'
        '<hp:run charPrIDRef="0"><hp:t>Hello rigorloom</hp:t></hp:run>'
        "</hp:p></hs:sec>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, payload in (
            ("mimetype", "application/hwp+zip"),
            ("Contents/header.xml", header),
            ("Contents/section0.xml", section),
        ):
            zi = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            zf.writestr(zi, payload, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _mutate(seed: bytes, rng: random.Random, count: int) -> list[bytes]:
    out = [seed, b"", seed[: len(seed) // 2]]
    for _ in range(count):
        b = bytearray(seed)
        if not b:
            out.append(rng.randbytes(rng.randint(1, 32)))
            continue
        op = rng.randint(0, 3)
        if op == 0:
            for _ in range(rng.randint(1, 4)):
                b[rng.randrange(len(b))] ^= rng.randint(1, 255)
        elif op == 1:
            b = b[: rng.randint(0, len(b))]
        elif op == 2:
            i = rng.randrange(len(b))
            b[i : i + 1] = rng.randbytes(rng.randint(1, 16))
        else:
            b.extend(rng.randbytes(rng.randint(1, 16)))
        out.append(bytes(b))
    return out


def main() -> int:
    rng = random.Random(20261209)
    hwpx = _make_minimal_hwpx()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zi = zipfile.ZipInfo("version.xml", date_time=(2026, 1, 1, 0, 0, 0))
        zf.writestr(zi, "<v/>", compress_type=zipfile.ZIP_DEFLATED)
    missing_header_zip = buf.getvalue()

    zip_ver64 = (
        b"PK\x01\x02\x00\x00@\x00" + b"\x00" * 58 + b"PK\x05\x06" + b"\x00" * 8 + b"C\x00\x00\x00" + b"\x00" * 6
    )
    zip_bad_comp = (
        b"PK\x03\x04" + b"\x00" * 54 + b"PK\x01\x02\x00\x00\x00\x00\x00\x00\x00\x01" + b"\x00" * 21
        + b"\x01" + b"\x00" * 33 + b"PK\x05\x06" + b"\x00" * 8 + b"C\x00\x00\x00:\x00\x00\x00\x00\x00"
    )
    zip_encrypted = bytearray(missing_header_zip)
    for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        i = zip_encrypted.find(sig)
        if i >= 0:
            zip_encrypted[i + off] |= 1
    zip_patched = bytearray(missing_header_zip)
    for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        i = zip_patched.find(sig)
        if i >= 0:
            zip_patched[i + off] |= 1 << 5
    zip_strong_enc = bytearray(missing_header_zip)
    for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        i = zip_strong_enc.find(sig)
        if i >= 0:
            zip_strong_enc[i + off] |= 1 << 6
    zip_bad_seek = (
        b"PK\x01\x02" + b"\x00" * 28 + b"\x01" + b"\x00" * 33
        + b"PK\x05\x06" + b"\x00" * 8 + b"C\x00\x00\x00\x00\x00\x00\x01\x00\x00"
    )

    seeds = {
        "form_inspect": [hwpx, missing_header_zip, b"PK\x03\x04\x00\x00"],
        "preedit": [
            hwpx,
            missing_header_zip,
            zip_ver64,
            zip_bad_comp,
            bytes(zip_encrypted),
            bytes(zip_patched),
            bytes(zip_strong_enc),
            zip_bad_seek,
            b"PK\x03\x04\x00\x00",
        ],
        "hwpx_tables": [
            b'<hs:sec><hp:tbl rowCnt="1" colCnt="1"><hp:tr><hp:tc>'
            b'<hp:cellAddr colAddr="0" rowAddr="0"/><hp:cellSpan colSpan="1" rowSpan="1"/>'
            b"<hp:p><hp:run><hp:t>cell</hp:t></hp:run></hp:p></hp:tc></hp:tr></hp:tbl></hs:sec>",
            b"<hp:tbl><hp:tc><hp:tbl></hp:tc></hp:tbl>",
        ],
        "hwpeqn_parse": [
            b"{a + b} over {c} + sqrt {x^2 + y_1}",
            b"left ( root {3} of {x} right )",
            b"{" * 40 + b"x" + b"}" * 40,
        ],
    }

    signatures: dict[str, str] = {}
    fixtures: dict[str, str] = {}
    total_probes = 0
    total_crashes = 0

    for target in sorted(PARSER_TARGETS):
        tdir = CORPUS_DIR / target
        tdir.mkdir(parents=True, exist_ok=True)
        for old in tdir.glob("*.bin"):
            old.unlink()

        seen: set[str] = set()
        candidates: list[bytes] = []
        for s in seeds[target]:
            candidates.extend(_mutate(s, rng, 60))

        wrote_clean = False
        with tempfile.TemporaryDirectory(prefix=f"rl_probe_{target}_") as td:
            tpath = Path(td)
            for data in candidates:
                total_probes += 1
                try:
                    run_target(target, data, tpath)
                    if not wrote_clean:
                        (tdir / "seed_00.bin").write_bytes(data)
                        wrote_clean = True
                except ContractViolation as cv:
                    total_crashes += 1
                    if cv.signature not in seen:
                        seen.add(cv.signature)
                        digest = hashlib.sha256(data).hexdigest()[:10]
                        fname = f"crash_{digest}.bin"
                        (tdir / fname).write_bytes(data)
                        rel = f"{target}/{fname}"
                        reason = f"{cv.exc_type} at {cv.location}: {cv.detail[:140]}"
                        signatures[cv.signature] = reason
                        fixtures[rel] = reason

    manifest = {
        "schema": "rigorloom-fuzz-xfail/v1",
        "probe_executions": total_probes,
        "crashes_observed": total_crashes,
        "unique_signatures": len(signatures),
        "signatures": dict(sorted(signatures.items())),
        "fixtures": dict(sorted(fixtures.items())),
    }
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"rigorloom probe: {total_probes} executions, {total_crashes} crashes, {len(signatures)} unique signatures")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""compat_matrix harness 的离线单元测试：smoke 实例化契约、sdist 测试退化口径、声明地板 n/a 口径、span 根因备注。"""

import argparse
import inspect
import json

import pytest

from scripts import compat_matrix as cm


def _load_instantiate():
    """加载 smoke 内嵌的实例化片段，返回 _instantiate 函数。"""
    ns = {"inspect": inspect, "__name__": "smoke_fragment"}
    exec(cm.INSTANTIATE_SNIPPET, ns)  # noqa: S102 — 片段即被测对象
    return ns["_instantiate"]


class _Sdk:
    logger = object()


class _LoggerOnSdk:
    def __init__(self, sdk=None):
        if sdk is None:
            raise AttributeError("'_LoggerOnSdk' object has no attribute 'logger'")
        self.logger = sdk.logger


class _SdkRequired:
    def __init__(self, sdk):
        self.sdk = sdk


class _Plain:
    def __init__(self):
        self.ok = True


def test_instantiate_injects_sdk_like_loader():
    instantiate = _load_instantiate()
    sdk = _Sdk()
    assert isinstance(instantiate(_LoggerOnSdk, sdk), _LoggerOnSdk)
    assert instantiate(_SdkRequired, sdk).sdk is sdk
    assert instantiate(_Plain, sdk).ok is True


def test_bare_instantiation_would_fail_without_sdk():
    with pytest.raises(AttributeError):
        _LoggerOnSdk()
    with pytest.raises(TypeError):
        _SdkRequired()


def test_smoke_code_embeds_instantiate_snippet():
    assert "__INSTANTIATE_SNIPPET__" not in cm.SMOKE_CODE
    assert "_instantiate(cls, sdk_obj)" in cm.SMOKE_CODE
    assert "sdk-instance" in cm.SMOKE_CODE


def test_collection_error_detection():
    interrupted = (
        "ERROR sdist/x-0.1.5/tests/test_request.py\n"
        "!!!!!!!!!!!! Interrupted: 6 errors during collection !!!!!!!!!!!!\n"
        "6 errors in 1.96s"
    )
    assert cm.is_collection_error(interrupted)
    failure = "FAILED tests/test_x.py::test_y - AssertionError: 1 != 2\n1 failed in 0.1s"
    assert not cm.is_collection_error(failure)


def test_classify_pytest_sdist_results_are_advisory():
    interrupted = "Interrupted: 6 errors during collection"
    assert cm.classify_pytest(0, "", "dist") == "pytest"
    assert cm.classify_pytest(5, "", "dist") == "no-test-suite"
    assert cm.classify_pytest(5, interrupted, "sdist") == "no-test-suite"
    # 安装产物（wheel）内的测试 collection 失败是真兼容信号，不得退化
    assert cm.classify_pytest(2, interrupted, "dist") == "fail"
    # sdist 是源码切片，缺上下文导致的 collection 失败与断言失败均为 advisory
    assert cm.classify_pytest(2, interrupted, "sdist") == "sdist-advisory"
    assert cm.classify_pytest(1, "1 failed", "sdist") == "sdist-advisory"
    # 其他 origin（无测试目录等）失败仍按真信号处理
    assert cm.classify_pytest(1, "boom", "") == "fail"


def _cells(pkg, version, statuses):
    return {f"{pkg}@{version}|{sdk}": {"status": st} for sdk, st in statuses.items()}


def test_span_note_marks_blocked_on_upstream_fix():
    pkg, version = "ErisPulse-BilibiliAdapter", "0.3.5"
    cells = _cells(pkg, version, {"2.7.1": "pass", "2.12.3": "pass", "2.13.0.dev0": "fail"})
    span = {"min_tested": "2.7.1", "max_tested": "2.13.0.dev0",
            "contiguous_from": "2.7.1", "contiguous_to": "2.12.3"}
    out = cm.apply_span_note(pkg, span, cells, version)
    assert out["blocked_on"] == "upstream-fix"
    assert "apscheduler" in out["note"]


def test_span_note_absent_when_latest_cell_passes():
    pkg, version = "ErisPulse-BilibiliAdapter", "0.3.5"
    cells = _cells(pkg, version, {"2.7.1": "pass", "2.13.0.dev0": "pass"})
    span = {"min_tested": "2.7.1", "max_tested": "2.13.0.dev0",
            "contiguous_from": "2.7.1", "contiguous_to": "2.13.0.dev0"}
    out = cm.apply_span_note(pkg, span, cells, version)
    assert "blocked_on" not in out


def test_span_note_absent_when_latest_cell_is_na():
    pkg, version = "ErisPulse-BilibiliAdapter", "0.3.5"
    cells = _cells(pkg, version, {"2.7.1": "pass", "2.13.0.dev0": "n/a"})
    span = {"min_tested": "2.7.1", "max_tested": "2.13.0.dev0",
            "contiguous_from": "2.7.1", "contiguous_to": "2.7.1"}
    out = cm.apply_span_note(pkg, span, cells, version)
    assert "blocked_on" not in out


# ---- 声明地板口径：低于地板的失败记 n/a（informational），≥ 地板失败维持 fail ----


def test_below_declared_floor_fail_becomes_na():
    cell = {"status": "fail", "summary": "smoke: AttributeError: boom"}
    out = cm.apply_declared_floor(cell, "2.10.0", "2.11.1")
    assert out["status"] == "n/a"
    assert out["summary"].startswith("below-declared-floor")
    assert "2.10.0 < 2.11.1" in out["summary"]
    assert "AttributeError: boom" in out["summary"]


def test_at_or_above_declared_floor_fail_stays_fail():
    at_floor = cm.apply_declared_floor(
        {"status": "fail", "summary": "smoke: boom"}, "2.11.1", "2.11.1")
    above_floor = cm.apply_declared_floor(
        {"status": "fail", "summary": "smoke: boom"}, "2.13.0.dev0", "2.12.3")
    assert at_floor["status"] == "fail"
    assert above_floor["status"] == "fail"
    assert not at_floor["summary"].startswith("below-declared-floor")
    assert not above_floor["summary"].startswith("below-declared-floor")


def test_pass_below_declared_floor_is_unchanged():
    cell = {"status": "pass", "summary": "smoke 3/3"}
    out = cm.apply_declared_floor(cell, "2.7.1", "2.11.1")
    assert out["status"] == "pass"
    assert out["summary"] == "smoke 3/3"


def test_missing_declaration_leaves_cell_unchanged():
    cell = {"status": "fail", "summary": "smoke: boom"}
    out = cm.apply_declared_floor(cell, "2.7.1", None)
    assert out["status"] == "fail"
    assert out["summary"] == "smoke: boom"


def test_declared_floor_reapplication_is_idempotent():
    cell = {"status": "fail", "summary": "smoke: boom"}
    cm.apply_declared_floor(cell, "2.10.0", "2.11.1")
    once = cell["summary"]
    cm.apply_declared_floor(cell, "2.10.0", "2.11.1")
    assert cell["summary"] == once
    assert cell["summary"].count("below-declared-floor") == 1


# ---- spans 语义：连续通过下界从声明地板起算；低于地板的格不参与 ----


def test_spans_contiguous_from_starts_at_declared_floor():
    pkg, version = "Demo", "1.0.0"
    cells = _cells(pkg, version, {"2.7.1": "pass", "2.11.1": "pass",
                                  "2.12.3": "pass", "2.13.0.dev0": "pass"})
    span = cm.compute_spans(cells, pkg, version, "2.11.1")
    assert span["min_tested"] == "2.7.1"
    assert span["max_tested"] == "2.13.0.dev0"
    assert span["contiguous_from"] == "2.11.1"
    assert span["contiguous_to"] == "2.13.0.dev0"
    assert span["declared_min"] == "2.11.1"


def test_spans_ignore_below_floor_cells():
    pkg, version = "Demo", "1.0.0"
    cells = _cells(pkg, version, {"2.7.1": "n/a", "2.11.1": "pass",
                                  "2.12.3": "pass", "2.13.0.dev0": "fail"})
    span = cm.compute_spans(cells, pkg, version, "2.11.1")
    assert span["contiguous_from"] == "2.11.1"
    assert span["contiguous_to"] == "2.12.3"
    assert span["declaration_mismatch"] is False


def test_spans_without_declaration_use_full_range():
    pkg, version = "Demo", "1.0.0"
    cells = _cells(pkg, version, {"2.7.1": "pass", "2.10.0": "fail",
                                  "2.11.1": "pass", "2.12.3": "pass"})
    span = cm.compute_spans(cells, pkg, version, None)
    assert span["contiguous_from"] == "2.11.1"
    assert span["contiguous_to"] == "2.12.3"
    assert span["declaration_mismatch"] is False


def test_declaration_mismatch_flags_pass_below_declared_floor():
    pkg, version = "Demo", "1.0.0"
    cells = _cells(pkg, version, {"2.7.1": "pass", "2.12.3": "pass"})
    span = cm.compute_spans(cells, pkg, version, "2.11.1")
    assert span["contiguous_from"] == "2.12.3"
    assert span["declaration_mismatch"] is True


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(path)


def test_aggregate_reclassifies_below_floor_and_syncs_floors(tmp_path):
    pkg = "ErisPulse-DemoAdapter"
    matrix = {
        "updated": "2026-01-01T00:00:00Z",
        "sdk_columns": ["2.7.1", "2.11.1", "2.12.3", "2.13.0.dev0"],
        "cells": {
            f"{pkg}@1.0.0|2.7.1": {"status": "fail", "summary": "smoke: old api",
                                   "seconds": 1, "tested_at": "t"},
            f"{pkg}@1.0.0|2.11.1": {"status": "fail", "summary": "smoke: at floor",
                                     "seconds": 1, "tested_at": "t"},
            f"{pkg}@1.0.0|2.12.3": {"status": "pass", "summary": "smoke 1/1",
                                     "seconds": 1, "tested_at": "t"},
            f"{pkg}@1.0.0|2.13.0.dev0": {"status": "pass", "summary": "smoke 1/1",
                                          "seconds": 1, "tested_at": "t"},
        },
        "spans": {},
        "packages": {pkg: {"version": "1.0.0", "upload_time": "u",
                           "min_sdk_version": "2.7.0", "container": "adapters"}},
    }
    packages_json = {"adapters": {"Demo": {
        "package": pkg, "version": "1.0.0", "min_sdk_version": "2.11.1"}}}
    detect = {"packages": {}, "new_sdk_versions": []}
    args = argparse.Namespace(
        matrix=_write(tmp_path / "compat-matrix.json", matrix),
        detect=_write(tmp_path / "detect.json", detect),
        results_dir=str(tmp_path / "results"),
        out=_write(tmp_path / "out.json", {}),
        packages_json=_write(tmp_path / "packages.json", packages_json),
    )
    (tmp_path / "results").mkdir()

    cm.cmd_aggregate(args)
    out = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))

    assert out["cells"][f"{pkg}@1.0.0|2.7.1"]["status"] == "n/a"
    assert out["cells"][f"{pkg}@1.0.0|2.7.1"]["summary"].startswith("below-declared-floor")
    assert out["cells"][f"{pkg}@1.0.0|2.11.1"]["status"] == "fail"
    assert out["cells"][f"{pkg}@1.0.0|2.12.3"]["status"] == "pass"
    assert out["packages"][pkg]["min_sdk_version"] == "2.11.1"
    span = out["spans"][pkg]
    assert span["contiguous_from"] == "2.12.3"
    assert span["contiguous_to"] == "2.13.0.dev0"
    assert span["declaration_mismatch"] is False


def test_detect_explicit_packages_force_rerun(monkeypatch, tmp_path):
    pkg = "ErisPulse-DemoAdapter"
    packages_json = {"adapters": {"Demo": {
        "package": pkg, "version": "1.0.0", "min_sdk_version": "2.11.1"}}}
    matrix = {
        "sdk_columns": ["2.7.1", "2.11.1"],
        "cells": {f"{pkg}@1.0.0|2.11.1": {"status": "pass"}},
        "packages": {pkg: {"version": "1.0.0", "upload_time": "u"}},
    }
    monkeypatch.setattr(cm, "sdk_releases", lambda: ["2.7.1", "2.11.1"])
    monkeypatch.setattr(cm, "pypi_latest", lambda name: ("1.0.0", "u"))
    args = argparse.Namespace(
        packages_json=_write(tmp_path / "packages.json", packages_json),
        matrix=_write(tmp_path / "compat-matrix.json", matrix),
        full=False,
        packages="Demo",
        out=str(tmp_path / "detect.json"),
        github_output=None,
    )
    cm.cmd_detect(args)
    out = json.loads((tmp_path / "detect.json").read_text(encoding="utf-8"))
    assert out["changed"] is True
    assert out["matrix_packages"] == [pkg]


def test_detect_unchanged_without_explicit_packages(monkeypatch, tmp_path):
    pkg = "ErisPulse-DemoAdapter"
    packages_json = {"adapters": {"Demo": {
        "package": pkg, "version": "1.0.0", "min_sdk_version": "2.11.1"}}}
    matrix = {
        "sdk_columns": ["2.7.1", "2.11.1"],
        "cells": {f"{pkg}@1.0.0|2.11.1": {"status": "pass"}},
        "packages": {pkg: {"version": "1.0.0", "upload_time": "u"}},
    }
    monkeypatch.setattr(cm, "sdk_releases", lambda: ["2.7.1", "2.11.1"])
    monkeypatch.setattr(cm, "pypi_latest", lambda name: ("1.0.0", "u"))
    args = argparse.Namespace(
        packages_json=_write(tmp_path / "packages.json", packages_json),
        matrix=_write(tmp_path / "compat-matrix.json", matrix),
        full=False,
        packages="",
        out=str(tmp_path / "detect.json"),
        github_output=None,
    )
    cm.cmd_detect(args)
    out = json.loads((tmp_path / "detect.json").read_text(encoding="utf-8"))
    assert out["changed"] is False
    assert out["matrix_packages"] == []

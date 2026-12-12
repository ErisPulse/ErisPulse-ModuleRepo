"""compat_matrix harness 的离线单元测试：smoke 实例化契约、sdist 测试退化口径、声明地板 n/a 口径、span 根因备注、分层档位判定。"""

import argparse
import inspect
import json
from pathlib import Path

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
    monkeypatch.setattr(cm, "kit_latest", lambda: ("0.2.0", None))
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
    monkeypatch.setattr(cm, "kit_latest", lambda: ("0.2.0", None))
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


# ---- P4 分层编排：conformance 档（契约断言）判定与缓存 ----

DRIVER = "ErisPulse-Storage-MySQL"


def test_conformance_skip_reason_by_container_and_kit_floor():
    # 驱动/CLI 无对应契约断言函数：整格 skip 并注明容器类型
    assert cm.conformance_skip_reason("drivers", "2.13.0.dev0") == \
        "no-contract-for-container:drivers"
    # SDK 列低于 ErisPulse-Testing 声明的最低框架版本：skip 而非 fail
    reason = cm.conformance_skip_reason("adapters", "2.7.1")
    assert reason.startswith("below-kit-min-sdk")
    assert "2.8.5" in reason
    # 可执行档位
    assert cm.conformance_skip_reason("adapters", "2.12.3") is None
    assert cm.conformance_skip_reason("modules", "2.13.0.dev0") is None


def test_cell_conformance_reusable_keyed_by_kit_version():
    cell = {"status": "pass", "conformance": {"status": "pass", "kit_version": "0.2.0"}}
    assert cm.cell_conformance_reusable(cell, "0.2.0", False) is True
    # kit 新版本发布 → 缓存失效，格需重跑契约
    assert cm.cell_conformance_reusable(cell, "0.3.0", False) is False
    # 强制重跑忽略缓存
    assert cm.cell_conformance_reusable(cell, "0.2.0", True) is False
    assert cm.cell_conformance_reusable({}, "0.2.0", False) is False
    running = {"conformance": {"status": "running", "kit_version": "0.2.0"}}
    assert cm.cell_conformance_reusable(running, "0.2.0", False) is False


def test_parse_probe_output_kit_unavailable():
    out = cm.parse_probe_output(
        'noise line\n'
        '{"status": "kit-unavailable", "summary": "ModuleNotFoundError: conformance"}\n')
    assert out["status"] == "kit-unavailable"
    assert "conformance" in out["summary"]
    # 输出不可解析按 fail 兜底（契约探针异常不得静默）
    assert cm.parse_probe_output("boom")["status"] == "fail"
    assert cm.parse_probe_output("")["status"] == "fail"
    # 未知状态值不采信
    assert cm.parse_probe_output('{"status": "running"}')["status"] == "fail"


def test_storage_ref_maps_prerelease_to_develop_branch():
    assert cm.storage_ref("2.13.0.dev0") == "Develop/v2"
    assert cm.storage_ref("2.12.3") == "v2.12.3"


def test_storage_backend_plan_skips_missing_dsn():
    plan = cm.storage_backend_plan({"ERISPULSE_STORAGE_MYSQL_HOST": "db.internal"})
    assert plan["sqlite"] == "run"
    assert plan["mysql"] == "run"
    assert plan["postgres"].startswith("skip(no-dsn")
    assert "ERISPULSE_STORAGE_POSTGRES_HOST" in plan["postgres"]
    full = cm.storage_backend_plan({
        "ERISPULSE_STORAGE_MYSQL_HOST": "m",
        "ERISPULSE_STORAGE_POSTGRES_HOST": "p",
    })
    assert set(full.values()) == {"run"}


def _driver_meta(version="0.1.4"):
    return {"version": version, "upload_time": "u",
            "min_sdk_version": "2.13.0.dev0", "container": "drivers"}


def test_storage_targets_only_floor_eligible_columns():
    columns = ["2.12.3", "2.13.0.dev0"]
    cells = {f"{DRIVER}@0.1.4|2.13.0.dev0": {"status": "pass"}}
    targets = cm.storage_targets(columns, {DRIVER: _driver_meta()}, cells)
    # 驱动声明地板 2.13.0.dev0：2.12.3 列不跑；缺结果的 dev 列入选并映射分支
    assert targets == [{"column": "2.13.0.dev0", "ref": "Develop/v2"}]
    # 已有定论结果 → 无变更不跑
    cells[f"{DRIVER}@0.1.4|2.13.0.dev0"]["storage"] = {"status": "pass"}
    assert cm.storage_targets(columns, {DRIVER: _driver_meta()}, cells) == []
    # 周刷新忽略缓存
    assert cm.storage_targets(columns, {DRIVER: _driver_meta()}, cells,
                              include_cached=True) == \
        [{"column": "2.13.0.dev0", "ref": "Develop/v2"}]


def _detect_fixture(tmp_path, packages_json, matrix, tier="auto",
                    conformance_force=False, packages="", github_output=None):
    return argparse.Namespace(
        packages_json=_write(tmp_path / "packages.json", packages_json),
        matrix=_write(tmp_path / "compat-matrix.json", matrix),
        full=False,
        packages=packages,
        out=str(tmp_path / "detect.json"),
        github_output=github_output,
        tier=tier,
        conformance_force=conformance_force,
    )


def test_detect_auto_tier_marks_version_diff_for_conformance(monkeypatch, tmp_path):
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
    monkeypatch.setattr(cm, "kit_latest", lambda: ("0.2.0", None))

    # cells 已测版本 == packages.json 版本 → 不触发 conformance
    args = _detect_fixture(tmp_path, packages_json, matrix)
    cm.cmd_detect(args)
    out = json.loads((tmp_path / "detect.json").read_text(encoding="utf-8"))
    assert out["conformance_packages"] == []
    assert out["changed"] is False

    # 包发新版（cells 里只有旧版本）→ conformance 档随之触发
    matrix["cells"] = {f"{pkg}@0.9.0|2.11.1": {"status": "pass"}}
    monkeypatch.setattr(cm, "pypi_latest", lambda name: ("1.0.0", "new-upload"))
    args = _detect_fixture(tmp_path, packages_json, matrix)
    cm.cmd_detect(args)
    out = json.loads((tmp_path / "detect.json").read_text(encoding="utf-8"))
    assert out["conformance_packages"] == [pkg]
    assert out["changed"] is True
    assert pkg in out["matrix_packages"]
    assert out["kit"]["version"] == "0.2.0"
    assert out["storage_targets"] == []


def test_detect_smoke_tier_never_schedules_conformance(monkeypatch, tmp_path):
    pkg = "ErisPulse-DemoAdapter"
    packages_json = {"adapters": {"Demo": {
        "package": pkg, "version": "2.0.0", "min_sdk_version": "2.11.1"}}}
    matrix = {
        "sdk_columns": ["2.11.1"],
        "cells": {f"{pkg}@1.0.0|2.11.1": {"status": "pass"}},
        "packages": {pkg: {"version": "1.0.0", "upload_time": "u"}},
    }
    monkeypatch.setattr(cm, "sdk_releases", lambda: ["2.11.1"])
    monkeypatch.setattr(cm, "pypi_latest", lambda name: ("2.0.0", "u"))

    def explode():
        raise AssertionError("smoke tier must not query the conformance kit")

    monkeypatch.setattr(cm, "kit_latest", explode)
    args = _detect_fixture(tmp_path, packages_json, matrix, tier="smoke")
    cm.cmd_detect(args)
    out = json.loads((tmp_path / "detect.json").read_text(encoding="utf-8"))
    assert out["conformance_packages"] == []
    assert out["kit"]["version"] is None
    assert out["changed"] is True


def test_detect_tier_all_schedules_weekly_conformance_and_storage(monkeypatch, tmp_path):
    adapter = "ErisPulse-DemoAdapter"
    packages_json = {
        "adapters": {"Demo": {"package": adapter, "version": "1.0.0",
                              "min_sdk_version": "2.11.1"}},
        "drivers": {"MySQL": {"package": DRIVER, "version": "0.1.4",
                              "min_sdk_version": "2.13.0.dev0"}},
    }
    matrix = {
        "sdk_columns": ["2.11.1", "2.13.0.dev0"],
        "cells": {
            f"{adapter}@1.0.0|2.11.1": {"status": "pass"},
            f"{adapter}@1.0.0|2.13.0.dev0": {
                "status": "pass",
                "conformance": {"status": "pass", "kit_version": "0.2.0"}},
            f"{DRIVER}@0.1.4|2.13.0.dev0": {"status": "pass"},
        },
        "packages": {adapter: {"version": "1.0.0", "upload_time": "u"},
                     DRIVER: {"version": "0.1.4", "upload_time": "u"}},
    }
    monkeypatch.setattr(cm, "sdk_releases", lambda: ["2.11.1", "2.13.0.dev0"])
    monkeypatch.setattr(cm, "pypi_latest",
                        lambda name: ("1.0.0", "u") if name == adapter else ("0.1.4", "u"))
    monkeypatch.setattr(cm, "kit_latest", lambda: ("0.2.0", None))

    # 包与 SDK 均无变化，tier=all 仍全量排 conformance 档并刷新存储列
    args = _detect_fixture(tmp_path, packages_json, matrix, tier="all")
    cm.cmd_detect(args)
    out = json.loads((tmp_path / "detect.json").read_text(encoding="utf-8"))
    assert out["changed"] is True
    assert out["conformance_packages"] == sorted([adapter, DRIVER])
    assert out["storage_targets"] == [{"column": "2.13.0.dev0", "ref": "Develop/v2"}]
    assert f"{DRIVER}==0.1.4" in out["storage_drivers"]

    # GITHUB_OUTPUT 的 storage_drivers 为 --drivers 口径（逗号分隔），不是 JSON 列表
    gh_out = tmp_path / "github_output"
    args = _detect_fixture(tmp_path, packages_json, matrix, tier="all",
                           github_output=str(gh_out))
    cm.cmd_detect(args)
    lines = dict(line.split("=", 1) for line in
                 gh_out.read_text(encoding="utf-8").splitlines() if "=" in line)
    assert lines["storage_drivers"] == f"{DRIVER}==0.1.4"


def test_aggregate_merges_conformance_and_storage_fields(tmp_path):
    pkg = "ErisPulse-DemoAdapter"
    adapter_cell = f"{pkg}@1.0.0|2.12.3"
    driver_cell = f"{DRIVER}@0.1.4|2.13.0.dev0"
    matrix = {
        "updated": "2026-01-01T00:00:00Z",
        "sdk_columns": ["2.12.3", "2.13.0.dev0"],
        "cells": {
            adapter_cell: {"status": "pass", "summary": "smoke 3/3",
                           "seconds": 1, "tested_at": "t"},
            driver_cell: {"status": "pass", "summary": "smoke 3/3",
                          "seconds": 1, "tested_at": "t"},
        },
        "spans": {},
        "packages": {pkg: {"version": "1.0.0", "upload_time": "u",
                           "min_sdk_version": "2.11.1", "container": "adapters"},
                     DRIVER: {"version": "0.1.4", "upload_time": "u",
                              "min_sdk_version": "2.13.0.dev0", "container": "drivers"}},
    }
    results = tmp_path / "results"
    results.mkdir()
    _write(results / f"{pkg}.json", {
        "pkg": pkg, "version": "1.0.0",
        "cells": {"2.12.3": {
            "status": "pass", "summary": "smoke 3/3", "seconds": 1,
            "tested_at": "t2",
            "conformance": {"status": "kit-unavailable",
                            "summary": "conformance module missing",
                            "kit_version": "0.1.0"}}}})
    storage = tmp_path / "storage"
    storage.mkdir()
    _write(storage / "2.13.0.dev0.json", {
        "sdk_column": "2.13.0.dev0", "sdk_ref": "Develop/v2",
        "status": "pass", "tested_at": "t3", "summary": "sqlite:pass; mysql:skip(no-dsn)",
        "backends": {"sqlite": "pass", "mysql": "skip(no-dsn)",
                     "postgres": "skip(no-dsn)"}})
    detect = {"packages": {}, "new_sdk_versions": []}
    args = argparse.Namespace(
        matrix=_write(tmp_path / "compat-matrix.json", matrix),
        detect=_write(tmp_path / "detect.json", detect),
        results_dir=str(results),
        storage_dir=str(storage),
        out=_write(tmp_path / "out.json", {}),
        packages_json=_write(tmp_path / "packages.json", {
            "adapters": {"Demo": {"package": pkg, "version": "1.0.0",
                                  "min_sdk_version": "2.11.1"}},
            "drivers": {"MySQL": {"package": DRIVER, "version": "0.1.4",
                                  "min_sdk_version": "2.13.0.dev0"}},
        }),
    )
    cm.cmd_aggregate(args)
    out = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))

    cell = out["cells"][adapter_cell]
    # conformance 红/不可用不污染 smoke 判定
    assert cell["status"] == "pass"
    assert cell["conformance"]["status"] == "kit-unavailable"
    assert cell["conformance"]["kit_version"] == "0.1.0"
    # storage 结果并入驱动格，smoke 判定保持
    driver = out["cells"][driver_cell]
    assert driver["status"] == "pass"
    assert driver["storage"]["status"] == "pass"
    assert driver["storage"]["backends"]["mysql"] == "skip(no-dsn)"


# ---- P4 稳健性：本地源码路径绝对化与内部错误显式失败 ----

DSN_ENVS = ("ERISPULSE_STORAGE_MYSQL_HOST", "ERISPULSE_STORAGE_MYSQL_PORT",
            "ERISPULSE_STORAGE_MYSQL_USER", "ERISPULSE_STORAGE_MYSQL_PASSWORD",
            "ERISPULSE_STORAGE_MYSQL_DATABASE",
            "ERISPULSE_STORAGE_POSTGRES_HOST", "ERISPULSE_STORAGE_POSTGRES_PORT",
            "ERISPULSE_STORAGE_POSTGRES_USER", "ERISPULSE_STORAGE_POSTGRES_PASSWORD",
            "ERISPULSE_STORAGE_POSTGRES_DATABASE")


def _storage_sdk(tmp_path):
    """构造含存储夹具的假 SDK 目录，返回 (root, 相对路径)。"""
    root = tmp_path / "ws"
    storage = root / "sdk" / "tests" / "conformance" / "storage"
    storage.mkdir(parents=True)
    (storage / "test_conformance.py").write_text("", encoding="utf-8")
    return root, "sdk"


def _fake_run(verdicts, calls):
    """按命令前缀返回虚构结果的 subprocess.run 替身。"""

    class _Result:
        def __init__(self, rc):
            self.returncode = rc
            self.stdout = ""
            self.stderr = "fake stderr" if rc else ""

    def run(cmd, **kwargs):
        calls.append((list(cmd), kwargs))
        head = cmd[0]
        if head == "uv" and "venv" in cmd[:3]:
            return _Result(verdicts.get("venv", 0))
        if head == "uv" and "install" in cmd[:3]:
            return _Result(verdicts.get("install", 0))
        return _Result(verdicts.get("pytest", 0))

    return run


def test_resolve_local_source_absolutizes_existing_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sdk-src").mkdir()
    resolved = cm.resolve_local_source("sdk-src")
    assert Path(resolved).is_absolute()
    assert Path(resolved) == (tmp_path / "sdk-src").resolve()
    # PyPI 规格与非路径值原样返回
    assert cm.resolve_local_source("ErisPulse==2.13.0.dev0") == "ErisPulse==2.13.0.dev0"
    assert cm.resolve_local_source("pkg-missing-dir") == "pkg-missing-dir"
    assert cm.resolve_local_source(None) is None


def test_storage_relative_sdk_dir_installed_as_absolute(tmp_path, monkeypatch):
    root, rel = _storage_sdk(tmp_path)
    monkeypatch.chdir(root)
    for env in DSN_ENVS:
        monkeypatch.delenv(env, raising=False)
    calls = []
    monkeypatch.setattr(cm.subprocess, "run", _fake_run({}, calls))
    args = argparse.Namespace(
        sdk_dir=rel, sdk_column="2.13.0.dev0", sdk_ref="Develop/v2",
        drivers="", out=str(tmp_path / "storage.json"))
    cm.cmd_storage(args)

    install = next(cmd for cmd, _ in calls
                   if cmd[:3] == ["uv", "pip", "install"])
    target = install[install.index("-e") + 1]
    assert Path(target).is_absolute()
    assert Path(target) == (root / "sdk").resolve()
    # pytest 以解析后的 SDK 目录为 cwd
    pytest_calls = [kw for cmd, kw in calls if "pytest" in cmd]
    assert pytest_calls and Path(pytest_calls[0]["cwd"]) == (root / "sdk").resolve()

    out = json.loads((tmp_path / "storage.json").read_text(encoding="utf-8"))
    assert out["status"] == "pass"
    assert out["backends"]["sqlite"] == "pass"
    assert out["backends"]["mysql"].startswith("skip(no-dsn")
    assert out["backends"]["postgres"].startswith("skip(no-dsn")


def test_storage_missing_fixtures_fails_explicitly(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = argparse.Namespace(
        sdk_dir="no-such-sdk", sdk_column="2.13.0.dev0", sdk_ref="Develop/v2",
        drivers="", out=str(tmp_path / "storage.json"))
    with pytest.raises(SystemExit) as excinfo:
        cm.cmd_storage(args)
    assert excinfo.value.code not in (0, None)
    # 内部错误不得落盘伪结果
    assert not (tmp_path / "storage.json").exists()


def test_storage_install_failure_fails_explicitly(tmp_path, monkeypatch):
    root, rel = _storage_sdk(tmp_path)
    monkeypatch.chdir(root)
    calls = []
    monkeypatch.setattr(cm.subprocess, "run",
                        _fake_run({"install": 1}, calls))
    args = argparse.Namespace(
        sdk_dir=rel, sdk_column="2.13.0.dev0", sdk_ref="Develop/v2",
        drivers="", out=str(tmp_path / "storage.json"))
    with pytest.raises(SystemExit) as excinfo:
        cm.cmd_storage(args)
    assert excinfo.value.code not in (0, None)
    assert not (tmp_path / "storage.json").exists()


def test_storage_venv_failure_fails_explicitly(tmp_path, monkeypatch):
    root, rel = _storage_sdk(tmp_path)
    monkeypatch.chdir(root)
    calls = []
    monkeypatch.setattr(cm.subprocess, "run", _fake_run({"venv": 1}, calls))
    args = argparse.Namespace(
        sdk_dir=rel, sdk_column="2.13.0.dev0", sdk_ref="Develop/v2",
        drivers="", out=str(tmp_path / "storage.json"))
    with pytest.raises(SystemExit) as excinfo:
        cm.cmd_storage(args)
    assert excinfo.value.code not in (0, None)

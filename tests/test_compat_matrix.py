"""compat_matrix harness 的离线单元测试：smoke 实例化契约、sdist 测试退化口径、span 根因备注。"""

import inspect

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

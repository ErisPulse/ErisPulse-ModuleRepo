"""包 × SDK 兼容矩阵增量测试 harness。

子命令：
    detect     对比 PyPI 与 compat-matrix.json，输出变更包 / 新 SDK 版本与矩阵包清单，
               并按档位（daily auto / weekly all / smoke / conformance / storage）
               产出 conformance 档包清单、kit 版本与真库存储列目标
    sample     为单个包生成 SDK 采样轴（声明 min 末 patch / 最新稳定 / 当前 dev；无声明走 N-2 窗口）
    run        执行单格（--pkg/--sdk）或整包计划（--plan，含失败区间二分补点，最多 2 层）；
               conformance 档在 smoke 之上下装 ErisPulse-Testing 并跑契约断言
    storage    从 SDK 仓指定 tag/branch 拉 tests/conformance/storage 夹具跑真库存储一致性用例
               （缺 DSN 的后端 skip 明示）
    aggregate  合并格结果到 compat-matrix.json（格级缓存复用未变格），按声明地板复核格判定，
               计算 spans 与声明失实标记，并入 conformance / storage 字段

格判定口径：run 只采集事实（pass/fail）；aggregate 引入 packages.json 的声明地板——
SDK 版本低于包声明 ``min_sdk_version`` 且失败属声明外预期，记 ``n/a``（informational，
summary 注 ``below-declared-floor``），不计入连续通过区间与红统计；≥ 地板的失败维持 ``fail``。

分层档位：daily 档只跑 smoke+声明地板（cheap）；conformance 档由包版本 diff（cells 已测
版本 vs packages.json）或每周触发，结果写入格的 ``conformance`` 字段，不改 ``status`` 语义；
ErisPulse-Testing 最新发布不含 conformance 模块时记 ``kit-unavailable``。storage 档由存储
驱动版本变更或每周触发，结果写入驱动格的 ``storage`` 字段。

仅依赖标准库；装包与 venv 由 uv 完成。包内测试离线执行（pytest-socket 仅放行回环，禁外网）。
"""

import argparse
import itertools
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path

PYPI_JSON = "https://pypi.org/pypi/{name}/json"
SDK_PACKAGE = "erispulse"
CONTAINERS = ("adapters", "drivers")
CELL_TIMEOUT = 600
BISECT_MAX_DEPTH = 2
HTTP_RETRIES = 4
ENTRY_GROUPS = (
    "erispulse.adapter",
    "erispulse.module",
    "erispulse.driver.storage",
    "erispulse.storage.backends",
    "erispulse.cli.commands",
)
TEST_DEPS = ("pytest", "pytest-asyncio", "pytest-socket")
BELOW_FLOOR_TAG = "below-declared-floor"

# conformance 档：ErisPulse-Testing 随包附带契约套件，装最新发布版本
KIT_PACKAGE = "ErisPulse-Testing"
KIT_MIN_SDK = "2.8.5"
CONFORMANCE_STATUSES = ("pass", "fail", "skip", "kit-unavailable")
CONTRACT_BY_CONTAINER = {
    "adapters": "assert_adapter_contract",
    "modules": "assert_module_contract",
}

# storage 真库档：后端包与 DSN 门控环境变量（SDK 仓 tests/conformance/storage 口径）
STORAGE_BACKENDS = ("sqlite", "mysql", "postgres")
STORAGE_GATES = {
    "sqlite": None,
    "mysql": "ERISPULSE_STORAGE_MYSQL_HOST",
    "postgres": "ERISPULSE_STORAGE_POSTGRES_HOST",
}
STORAGE_DRIVER_PACKAGES = {
    "mysql": "ErisPulse-Storage-MySQL",
    "postgres": "ErisPulse-Storage-Postgres",
}
STORAGE_SUITE = Path("tests") / "conformance" / "storage" / "test_conformance.py"
STORAGE_TIMEOUT = 1800
STORAGE_DEFINITIVE = ("pass", "fail")


# 与 SDK AdapterManager.register 的实例化契约一致：
# __init__ 除 self 外有参数 → 注入 SDK 单例；无参数 → 裸实例化
INSTANTIATE_SNIPPET = r"""
def _instantiate(cls, sdk_obj):
    params = [
        p
        for p in inspect.signature(cls.__init__).parameters.values()
        if p.name != "self"
    ]
    return cls(sdk_obj) if params else cls()
"""

# 已知红的根因备注：仅在对应包最新列仍失败时附加到 span，上游修复后重跑即消失
SPAN_NOTES = {
    "ErisPulse-BilibiliAdapter": {
        "blocked_on": "upstream-fix",
        "note": (
            "2.13.0.dev0 失败：SDK 2.13 移除 apscheduler 传递依赖，"
            "BilibiliAdapter 未自声明依赖（No module named 'apscheduler.schedulers'），"
            "待上游修复版本发布后增量刷新"
        ),
    },
}

SMOKE_CODE = r"""
import importlib.metadata as md
import inspect
import json

GROUPS = (
    "erispulse.adapter",
    "erispulse.module",
    "erispulse.driver.storage",
    "erispulse.storage.backends",
    "erispulse.cli.commands",
)
checks = []


def check(name, fn):
    try:
        detail = fn()
        checks.append({"name": name, "ok": True,
                       "detail": "" if detail is None else str(detail)[:160]})
    except Exception as e:
        checks.append({"name": name, "ok": False,
                       "detail": f"{type(e).__name__}: {e}"[:300]})


eps = []
for g in GROUPS:
    try:
        eps.extend(md.entry_points(group=g))
    except Exception as e:
        checks.append({"name": f"entry-points:{g}", "ok": False, "detail": str(e)[:300]})

loaded = {}
for ep in eps:
    def load(ep=ep):
        obj = ep.load()
        loaded[ep.group + ":" + ep.name] = (ep, obj)
        return getattr(obj, "__name__", type(obj).__name__)
    check(f"entry-point:{ep.group}:{ep.name}", load)

builder = None
try:
    from ErisPulse.Core.Bases import config_schema as cs
    for name in ("get_config_schema", "resolve_config_schema"):
        if hasattr(cs, name):
            builder = getattr(cs, name)
            break
    if builder is None:
        raise RuntimeError("no schema builder in config_schema")
except Exception as e:
    checks.append({"name": "schema-builder", "ok": False, "detail": str(e)[:300]})

sdk_obj = None
try:
    from ErisPulse import sdk as _sdk
    sdk_obj = _sdk
except Exception as e:
    checks.append({"name": "sdk-instance", "ok": False,
                   "detail": f"{type(e).__name__}: {e}"[:300]})

__INSTANTIATE_SNIPPET__

for key, (ep, obj) in loaded.items():
    candidates = []
    if isinstance(obj, type):
        candidates.append(obj)
    elif ep.group in ("erispulse.driver.storage", "erispulse.storage.backends"):
        candidates.extend(v for v in vars(obj).values()
                          if isinstance(v, type) and hasattr(v, "ConfigClass"))
    for cls in candidates:
        if ep.group in ("erispulse.adapter", "erispulse.module"):
            check(f"instantiate:{ep.name}",
                  lambda cls=cls: type(_instantiate(cls, sdk_obj)).__name__)
        cfg = getattr(cls, "ConfigClass", None)
        if cfg is not None and builder is not None:
            check(f"config-schema:{ep.name}", lambda cfg=cfg: len(builder(cfg)))

if any(ep.group in ("erispulse.driver.storage", "erispulse.storage.backends")
       for ep, _ in loaded.values()):
    def registry():
        from ErisPulse.Core.storage import get_registered_backends
        names = [b for b in get_registered_backends() if b != "sqlite"]
        if not names:
            raise RuntimeError("no external storage backend registered")
        return ",".join(names)
    check("driver-registry", registry)

print(json.dumps({"checks": checks}))
"""
SMOKE_CODE = SMOKE_CODE.replace("__INSTANTIATE_SNIPPET__", INSTANTIATE_SNIPPET.strip())

# conformance 档探针：装 ErisPulse-Testing 后在格 venv 内跑对应容器的契约断言；
# 套件缺失（旧发布未含 conformance 模块）输出 kit-unavailable 供格判定 skip
CONFORMANCE_CODE = r"""
import asyncio
import importlib.metadata as md
import json
import sys

try:
    from ErisPulse_Testing import conformance as kit
except Exception as e:
    print(json.dumps({"status": "kit-unavailable",
                      "summary": f"conformance module missing: {type(e).__name__}: {e}"[:300]}))
    raise SystemExit(0)

contract = sys.argv[1]
table = {
    "adapters": ("assert_adapter_contract", "erispulse.adapter"),
    "modules": ("assert_module_contract", "erispulse.module"),
}
if contract not in table:
    print(json.dumps({"status": "skip",
                      "summary": f"no-contract-for-container:{contract}"}))
    raise SystemExit(0)
name, group = table[contract]
fn = getattr(kit, name, None)
if fn is None:
    print(json.dumps({"status": "kit-unavailable",
                      "summary": f"suite lacks {name}"}))
    raise SystemExit(0)

try:
    eps = list(md.entry_points(group=group))
except Exception as e:
    print(json.dumps({"status": "fail",
                      "summary": f"entry_points: {type(e).__name__}: {e}"[:300]}))
    raise SystemExit(0)
if not eps:
    print(json.dumps({"status": "fail", "summary": f"no {group} entry points"}))
    raise SystemExit(0)

failures = []
passed = []
for ep in eps:
    try:
        obj = ep.load()
        report = asyncio.run(fn(obj))
        checks = getattr(report, "checks", []) or []
        ok = sum(1 for c in checks if getattr(c, "status", "") == "pass")
        skipped = sum(1 for c in checks if getattr(c, "status", "") == "skip")
        passed.append(f"{ep.name}: {ok}/{len(checks)} pass, {skipped} skip")
    except AssertionError as e:
        failures.append(f"{ep.name}: {str(e)[:400]}")
    except Exception as e:
        failures.append(f"{ep.name}: {type(e).__name__}: {e}"[:400])

summary = "; ".join(failures if failures else passed)
print(json.dumps({"status": "pass" if not failures else "fail",
                  "summary": summary[:800], "contract": name}))
"""


FIND_TESTS_CODE = r"""
import importlib.metadata as md
import json
import pathlib
import sys

dist = md.distribution(sys.argv[1])
base = pathlib.Path(dist.locate_file(""))
dirs = set()
for f in dist.files or []:
    parts = pathlib.PurePosixPath(str(f)).parts
    if "tests" in parts:
        i = parts.index("tests")
        dirs.add(str(base.joinpath(*parts[: i + 1])))
print(json.dumps(sorted(dirs)))
"""


def now_iso():
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def vkey(version):
    """版本排序键：dev < rc/ab < 稳定 < post；兼容 -dev.N 与 .devN 两种写法。"""
    v = version.strip().replace("-dev.", ".dev").replace("-rc", "rc")
    m = re.match(r"^(\d+(?:\.\d+)*)(.*)$", v)
    if not m:
        return (0, 0, 0, 0, 2, 0)
    nums = [int(x) for x in m.group(1).split(".")]
    nums += [0] * (4 - len(nums))
    suffix = m.group(2).lstrip(".").lower()
    if not suffix:
        return (*nums[:4], 2, 0)
    dm = re.match(r"dev(\d+)", suffix)
    if dm:
        return (*nums[:4], 0, int(dm.group(1)))
    pm = re.match(r"post(\d+)", suffix)
    if pm:
        return (*nums[:4], 3, int(pm.group(1)))
    rm = re.match(r"(?:rc|a|b)(\d+)", suffix)
    if rm:
        return (*nums[:4], 1, int(rm.group(1)))
    return (*nums[:4], 2, 0)


def is_prerelease(version):
    return vkey(version)[4] < 2


def http_json(url):
    last = None
    for attempt in range(HTTP_RETRIES):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "erispulse-compat-matrix"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001 — 网络重试兜底
            last = e
            time.sleep(1 + attempt * 2)
    raise RuntimeError(f"GET {url} failed: {last}")


def load_json(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def write_json(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_packages(packages_json):
    data = load_json(packages_json, {})
    out = {}
    for container in CONTAINERS:
        for name, entry in (data.get(container) or {}).items():
            if entry.get("hidden"):
                continue
            pkg = entry.get("package")
            if not pkg:
                continue
            out[pkg] = {
                "entry": name,
                "container": container,
                "version": entry.get("version"),
                "min_sdk_version": entry.get("min_sdk_version"),
            }
    return out


def sdk_releases():
    data = http_json(PYPI_JSON.format(name=SDK_PACKAGE))
    versions = []
    for ver, files in (data.get("releases") or {}).items():
        if not files or all(f.get("yanked") for f in files):
            continue
        versions.append(ver)
    return sorted(versions, key=vkey)


def latest_stable(releases):
    stable = [v for v in releases if not is_prerelease(v)]
    return stable[-1] if stable else None


def current_dev(releases, stable):
    devs = [v for v in releases if is_prerelease(v) and stable and vkey(v) > vkey(stable)]
    return devs[-1] if devs else None


def last_patch_of_minor(releases, major, minor):
    cands = [v for v in releases
             if not is_prerelease(v) and vkey(v)[0] == major and vkey(v)[1] == minor]
    return cands[-1] if cands else None


def pypi_latest(pkg):
    data = http_json(PYPI_JSON.format(name=pkg))
    version = data["info"]["version"]
    files = data.get("urls") or (data.get("releases") or {}).get(version) or []
    upload_time = files[0].get("upload_time_iso_8601") if files else None
    return version, upload_time


def kit_latest():
    """探测 ErisPulse-Testing 最新发布版本；失败降级为 (None, 错误摘要)。"""
    try:
        data = http_json(PYPI_JSON.format(name=KIT_PACKAGE))
        return data["info"]["version"], None
    except Exception as e:  # noqa: BLE001 — kit 探测失败不阻塞 smoke 档
        return None, f"{type(e).__name__}: {e}"[:200]


def tested_versions(cells, pkg):
    """矩阵中该包已测过的版本集合（从格键 ``pkg@version|sdk`` 提取）。"""
    prefix = f"{pkg}@"
    versions = set()
    for key in cells:
        if key.startswith(prefix):
            versions.add(key[len(prefix):].rsplit("|", 1)[0])
    return versions


def conformance_skip_reason(container, sdk):
    """conformance 档格级跳过原因；None 表示可执行契约断言。

    无对应容器断言函数（驱动/CLI）或 SDK 列低于 kit 声明的最低框架版本时
    返回 skip 原因，结果记 ``skip`` 而非 ``fail``。
    """
    if container not in CONTRACT_BY_CONTAINER:
        return f"no-contract-for-container:{container}"
    if vkey(sdk) < vkey(KIT_MIN_SDK):
        return f"below-kit-min-sdk ({sdk} < {KIT_MIN_SDK})"
    return None


def cell_conformance_reusable(cell, kit_version, force=False):
    """格内 conformance 结果是否可复用：同 kit 版本且有定论结果。"""
    if force:
        return False
    conf = (cell or {}).get("conformance")
    if not isinstance(conf, dict):
        return False
    return (conf.get("status") in CONFORMANCE_STATUSES
            and conf.get("kit_version") == kit_version)


def parse_probe_output(text):
    """解析契约探针输出：取最后一行合法 JSON；不可解析按 fail 兜底。"""
    for line in reversed((text or "").strip().splitlines()):
        data = None
        try:
            data = json.loads(line)
        except Exception:  # noqa: BLE001 — 非 JSON 行跳过，继续向上找
            data = None
        if isinstance(data, dict) and data.get("status") in CONFORMANCE_STATUSES:
            return data
    return {"status": "fail", "summary": "probe output unparseable: " + tail(text, 200)}


def conformance_result(status, summary, kit_version=None, contract=None):
    """构造格的 conformance 结果字典。"""
    result = {
        "status": status,
        "summary": (summary or "")[:800],
        "kit_version": kit_version,
        "tested_at": now_iso(),
    }
    if contract:
        result["contract"] = contract
    return result


def storage_ref(version):
    """SDK 列 → SDK 仓 checkout ref：预发布走 Develop/v2，稳定版走 v 前缀 tag。"""
    return "Develop/v2" if is_prerelease(version) else f"v{version}"


def storage_backend_plan(env):
    """真库档后端执行计划：缺 DSN 门控环境变量的后端显式 skip(no-dsn)。"""
    plan = {}
    for backend in STORAGE_BACKENDS:
        gate = STORAGE_GATES[backend]
        if gate and not env.get(gate):
            plan[backend] = f"skip(no-dsn:{gate})"
        else:
            plan[backend] = "run"
    return plan


def storage_targets(columns, packages, cells, include_cached=False):
    """真库档执行目标：驱动声明地板内的 SDK 列，按列去重并映射 SDK 仓 ref。

    ``include_cached=False`` 时跳过已有 ``pass``/``fail`` 定论结果的列
    （无变更不跑）；周刷新传 True 忽略缓存。
    """
    targets = {}
    drivers = {p: m for p, m in packages.items() if m.get("container") == "drivers"}
    for pkg, meta in drivers.items():
        floor = meta.get("min_sdk_version")
        eligible = [c for c in columns if not floor or vkey(c) >= vkey(floor)]
        for column in eligible:
            if not include_cached:
                cell = cells.get(f"{pkg}@{meta['version']}|{column}") or {}
                status = (cell.get("storage") or {}).get("status")
                if status in STORAGE_DEFINITIVE:
                    continue
            targets[column] = {"column": column, "ref": storage_ref(column)}
    return [targets[k] for k in sorted(targets, key=vkey)]



def cmd_detect(args):
    tier = getattr(args, "tier", None) or "auto"
    conformance_force = bool(getattr(args, "conformance_force", False))
    packages = read_packages(args.packages_json)
    matrix = load_json(args.matrix, {}) or {}
    recorded = matrix.get("packages") or {}
    cells = matrix.get("cells") or {}
    columns = matrix.get("sdk_columns") or []
    releases = sdk_releases()
    stable = latest_stable(releases)
    dev = current_dev(releases, stable)

    changed_packages = []
    info = {}
    for pkg, meta in packages.items():
        try:
            version, upload_time = pypi_latest(pkg)
        except Exception as e:  # noqa: BLE001 — 单包探测失败降级
            print(f"warn: PyPI lookup failed for {pkg}: {e}", file=sys.stderr)
            version, upload_time = meta.get("version"), None
        info[pkg] = {**meta, "version": version, "upload_time": upload_time}
        prev = recorded.get(pkg) or {}
        has_cells = any(k.startswith(f"{pkg}@") for k in cells)
        if (not has_cells or prev.get("version") != version
                or (upload_time and prev.get("upload_time") != upload_time)):
            changed_packages.append(pkg)

    max_column = max(columns, key=vkey) if columns else None
    new_sdks = [v for v in releases if max_column and vkey(v) > vkey(max_column)]

    selected = args.packages.split(",") if args.packages else None
    if selected:
        selected = [p.strip() for p in selected if p.strip()]
        info = {p: m for p, m in info.items() if p in selected or m["entry"] in selected}
        changed_packages = [p for p in changed_packages if p in info]
        # 显式列出包名即要求本轮重跑：版本未变也进入矩阵
        changed_packages = sorted(set(changed_packages) | set(info))

    # 档位：conformance 档包清单（包版本 diff：cells 已测版本 vs packages.json）
    if tier in ("smoke", "storage"):
        conformance_packages = []
    elif tier in ("weekly", "all", "conformance"):
        conformance_packages = sorted(info)
    else:
        conformance_packages = sorted(
            p for p, m in info.items()
            if p in changed_packages or m["version"] not in tested_versions(cells, p)
        )

    # kit 版本：仅 conformance 可能执行的档位才探测 PyPI
    if tier in ("auto", "weekly", "all", "conformance"):
        kit_version, kit_error = kit_latest()
    else:
        kit_version, kit_error = None, f"tier-{tier}"
    kit = {"package": KIT_PACKAGE, "version": kit_version, "error": kit_error}

    # storage 真库档：驱动版本变更（auto）或周刷新触发
    if tier == "smoke" or tier == "conformance":
        storage_targets_out = []
    elif tier in ("weekly", "all", "storage"):
        storage_targets_out = storage_targets(columns, info, cells, include_cached=True)
    else:
        drivers_changed = any(info[p].get("container") == "drivers"
                              for p in changed_packages if p in info)
        storage_targets_out = (
            storage_targets(columns, info, cells) if drivers_changed else [])
    storage_drivers = [f"{p}=={m['version']}"
                       for p, m in info.items() if m.get("container") == "drivers"]
    if args.full or new_sdks:
        matrix_packages = sorted(info)
    else:
        matrix_packages = sorted(set(changed_packages) | set(conformance_packages))
    if selected:
        matrix_packages = sorted(set(matrix_packages) & set(info))

    result = {
        "generated_at": now_iso(),
        "changed": bool(matrix_packages),
        "full": bool(args.full),
        "tier": tier,
        "matrix_packages": matrix_packages,
        "changed_packages": sorted(changed_packages),
        "conformance_packages": conformance_packages,
        "conformance_force": conformance_force,
        "kit": kit,
        "storage_targets": storage_targets_out,
        "storage_drivers": storage_drivers,
        "new_sdk_versions": new_sdks,
        "sdk_releases": releases,
        "latest_stable": stable,
        "current_dev": dev,
        "packages": info,
    }
    write_json(args.out, result)
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as fh:
            fh.write(f"changed={'true' if result['changed'] else 'false'}\n")
            fh.write(f"packages={json.dumps(matrix_packages)}\n")
            fh.write(f"full={'true' if args.full else 'false'}\n")
            fh.write(f"conformance_packages={json.dumps(conformance_packages)}\n")
            fh.write(f"kit_version={kit_version or ''}\n")
            fh.write(f"conformance_force={'true' if conformance_force else 'false'}\n")
            fh.write(f"storage_targets={json.dumps(storage_targets_out)}\n")
            # --drivers 口径为逗号分隔安装项，非 JSON 列表
            fh.write(f"storage_drivers={','.join(storage_drivers)}\n")
    print(f"changed={result['changed']} packages={len(matrix_packages)} "
          f"new_sdks={new_sdks} tier={tier} conformance={len(conformance_packages)} "
          f"kit={kit_version} storage={len(storage_targets_out)}")


def sample_axis(pkg, detect):
    info = detect["packages"][pkg]
    releases = detect["sdk_releases"]
    stable = detect.get("latest_stable") or latest_stable(releases)
    dev = detect.get("current_dev")
    declared = info.get("min_sdk_version")
    new_sdks = detect.get("new_sdk_versions") or []
    force = detect.get("full", False)

    if not force and pkg not in detect.get("changed_packages", []) and new_sdks:
        axis = list(new_sdks)
    else:
        axis = []
        if declared:
            nums = [int(x) for x in re.match(r"^(\d+(?:\.\d+)*)", declared.replace("-dev.", ".dev")).group(1).split(".")]
            point = last_patch_of_minor(releases, nums[0], nums[1] if len(nums) > 1 else 0)
            if point is None:
                ge = [v for v in releases if not is_prerelease(v) and vkey(v) >= vkey(declared)]
                point = ge[0] if ge else stable
            axis.append(point)
        else:
            minors = sorted({(vkey(v)[0], vkey(v)[1]) for v in releases if not is_prerelease(v)})
            for major, minor in minors[-3:]:
                point = last_patch_of_minor(releases, major, minor)
                if point:
                    axis.append(point)
        if stable:
            axis.append(stable)
        if dev:
            axis.append(dev)
        axis.extend(new_sdks)

    seen = set()
    ordered = []
    for v in sorted(axis, key=vkey):
        if v and v not in seen:
            seen.add(v)
            ordered.append(v)
    return ordered


def cmd_sample(args):
    detect = load_json(args.detect)
    pkg = args.pkg
    if pkg not in detect["packages"]:
        raise SystemExit(f"package {pkg} not in detect output")
    meta = detect["packages"][pkg]
    plan = {
        "pkg": pkg,
        "version": meta["version"],
        "container": meta.get("container"),
        "force": detect.get("full", False),
        "cells": sample_axis(pkg, detect),
        "releases": detect["sdk_releases"],
        "conformance": pkg in (detect.get("conformance_packages") or []),
        "conformance_force": bool(detect.get("conformance_force")),
        "kit": detect.get("kit") or {},
    }
    write_json(args.out, plan)
    print(f"{pkg}@{plan['version']} axis={plan['cells']} "
          f"conformance={plan['conformance']}")


def tail(text, limit=400):
    text = (text or "").strip()
    return text[-limit:]


def is_collection_error(output):
    """pytest 输出是否因测试收集失败中断（区别于真实用例失败）。"""
    low = (output or "").lower()
    return "during collection" in low or "error collecting" in low


def classify_pytest(returncode, output, origin):
    """判定 pytest 运行结果口径。

    安装产物（``dist``）内的测试失败一律真信号；sdist 只是源码分发切片，
    缺打包上下文（conftest/文档/夹具）属 harness 口径问题，结果为 advisory，
    不进入格判定（smoke-only 口径）。
    """
    if returncode == 0:
        return "pytest"
    if returncode == 5:
        return "no-test-suite"
    if origin == "sdist":
        return "sdist-advisory"
    return "fail"


def run_cell(pkg, version, sdk, sdk_source=None, timeout=CELL_TIMEOUT, *,
             cached=None, conformance=False, container=None, kit=None,
             kit_source=None):
    """执行单格：smoke 判定（可复用缓存）+ 可选 conformance 契约断言。

    :param cached: 矩阵中已有的同格结果（smoke 判定直接复用，仅补跑契约档）
    :param conformance: 是否执行契约断言
    :param container: 包的容器类型（adapters/modules 有对应断言函数）
    :param kit: ``{"version": ...}`` 期望的 ErisPulse-Testing 版本（None 装最新）
    :param kit_source: 本地 kit 源码路径（仅本地抽样用，替代 PyPI 安装）
    """
    started = time.monotonic()
    deadline = started + timeout
    kit = kit or {}
    result = {"status": "fail", "summary": "", "seconds": 0.0, "tested_at": now_iso()}

    # 契约档跳过判定发生在建 venv 之前（省资源）
    if conformance:
        reason = conformance_skip_reason(container, sdk)
        if reason:
            result["conformance"] = conformance_result("skip", reason)
            conformance = False
    if cached is not None:
        result["status"] = cached.get("status", "fail")
        result["summary"] = cached.get("summary", "")
    smoke_needed = cached is None

    def remaining():
        return max(1.0, deadline - time.monotonic())

    with tempfile.TemporaryDirectory(prefix="compat-cell-") as td:
        td = Path(td)
        venv = td / ".venv"
        py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

        def sh(cmd, cwd=None):
            return subprocess.run(cmd, check=False, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace",
                                  timeout=remaining(), cwd=str(cwd or td))

        try:
            r = sh(["uv", "venv", str(venv), "--python", "3.12"])
            if r.returncode != 0:
                result["summary"] = "venv: " + tail(r.stderr)
                return result
            install = ["uv", "pip", "install", "--python", str(py)]
            if sdk_source or is_prerelease(sdk):
                install.append("--prerelease=allow")
            install.append(sdk_source or f"ErisPulse=={sdk}")
            install.append(f"{pkg}=={version}")
            install.extend(TEST_DEPS)
            r = sh(install)
            if r.returncode != 0:
                result["summary"] = "install: " + tail(r.stderr)
                return result

            if smoke_needed:
                smoke = td / "smoke.py"
                smoke.write_text(SMOKE_CODE, encoding="utf-8")
                r = sh([str(py), str(smoke)])
                checks = []
                smoke_ok = False
                try:
                    checks = json.loads(r.stdout.strip().splitlines()[-1])["checks"]
                    smoke_ok = r.returncode == 0 and all(c["ok"] for c in checks)
                except Exception:  # noqa: BLE001 — 冒烟输出解析失败按 fail 处理
                    checks = []
                failed = [c for c in checks if not c["ok"]]
                if not smoke_ok:
                    detail = failed[0]["name"] + " — " + failed[0]["detail"] if failed else tail(r.stderr or r.stdout)
                    result["summary"] = f"smoke: {detail}"
                    return result
                summary = f"smoke {len(checks)}/{len(checks)}"

                tests_dirs, tests_origin = find_tests(sh, py, pkg, version, td)
                if tests_dirs:
                    cmd = [str(py), "-m", "pytest", *tests_dirs, "-q",
                           "-p", "no:cacheprovider", "--allow-hosts", "127.0.0.1,::1"]
                    for d in tests_dirs:
                        cmd += ["--ignore", str(Path(d) / "manual")]
                    r = sh(cmd)
                    verdict = classify_pytest(r.returncode, r.stdout + r.stderr, tests_origin)
                    if verdict == "pytest":
                        summary += "; pytest " + tail(r.stdout, 120).splitlines()[-1]
                    elif verdict == "no-test-suite":
                        summary += "; no-test-suite"
                    elif verdict == "sdist-advisory":
                        if is_collection_error(r.stdout + r.stderr):
                            summary += "; sdist-tests-unrunnable (collection error)"
                        else:
                            summary += "; sdist-tests-failed (advisory, sdist origin)"
                    else:
                        result["summary"] = summary + "; pytest: " + tail(r.stdout or r.stderr)
                        return result
                else:
                    summary += "; no-test-suite"
                result["status"] = "pass"
                result["summary"] = summary

            if conformance:
                result["conformance"] = run_conformance_probe(
                    sh, py, td, container, kit, kit_source, sdk)
            return result
        except subprocess.TimeoutExpired:
            result["summary"] = f"timeout >{timeout}s"
            return result
        except Exception as e:  # noqa: BLE001 — 单格异常记入结果
            result["summary"] = f"{type(e).__name__}: {e}"[:400]
            return result
        finally:
            result["seconds"] = round(time.monotonic() - started, 1)


def run_conformance_probe(sh, py, td, container, kit, kit_source, sdk):
    """在格 venv 内安装 ErisPulse-Testing 并执行契约断言，返回 conformance 结果。"""
    if kit_source:
        spec = [str(kit_source)]
        editable = Path(kit_source).is_dir()
    else:
        spec = [f"{KIT_PACKAGE}=={kit['version']}" if kit.get("version") else KIT_PACKAGE]
        editable = False
    install = ["uv", "pip", "install", "--python", str(py)]
    if is_prerelease(sdk):
        install.append("--prerelease=allow")
    if editable:
        install.append("-e")
    install.extend(spec)
    try:
        r = sh(install)
    except subprocess.TimeoutExpired:
        return conformance_result("kit-unavailable", "kit install timeout")
    if r.returncode != 0:
        return conformance_result("kit-unavailable",
                                  "kit install failed: " + tail(r.stderr, 300))

    kit_version = None
    try:
        r = sh([str(py), "-c",
                "import importlib.metadata as md; print(md.version('ErisPulse-Testing'))"])
        if r.returncode == 0:
            kit_version = r.stdout.strip().splitlines()[-1].strip() or None
    except subprocess.TimeoutExpired:
        pass

    probe = td / "conformance_probe.py"
    probe.write_text(CONFORMANCE_CODE, encoding="utf-8")
    try:
        r = sh([str(py), str(probe), container or ""])
    except subprocess.TimeoutExpired:
        return conformance_result("fail", "contract probe timeout", kit_version)
    out = parse_probe_output(r.stdout)
    return conformance_result(out.get("status", "fail"),
                              out.get("summary", ""), kit_version,
                              out.get("contract"))


def find_tests(sh, py, pkg, version, td):
    """定位测试目录，返回 (dirs, origin)；origin 为 dist（安装产物）或 sdist。"""
    r = sh([str(py), "-c", FIND_TESTS_CODE, pkg])
    dirs = []
    if r.returncode == 0:
        try:
            dirs = [d for d in json.loads(r.stdout.strip().splitlines()[-1]) if Path(d).is_dir()]
        except Exception:  # noqa: BLE001 — 解析失败回落 sdist 探测
            dirs = []
    if dirs:
        return dirs, "dist"
    try:
        data = http_json(PYPI_JSON.format(name=pkg))
        files = (data.get("releases") or {}).get(version) or data.get("urls") or []
        sdist = next((u for u in files if u.get("packagetype") == "sdist"), None)
        if sdist is None:
            return [], ""
        archive = td / "sdist.bin"
        req = urllib.request.Request(sdist["url"], headers={"User-Agent": "erispulse-compat-matrix"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            archive.write_bytes(resp.read())
        src = td / "sdist"
        src.mkdir()
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(src)
        else:
            with tarfile.open(archive) as tf:
                tf.extractall(src, filter="data")
        found = []
        for root, subdirs, _ in os.walk(src):
            if "manual" in subdirs:
                subdirs.remove("manual")
            if Path(root).name == "tests":
                found.append(root)
                subdirs.clear()
        return found, "sdist"
    except Exception:  # noqa: BLE001 — sdist 探测失败视为无测试套件
        return [], ""


def bisect_midpoints(tested, releases):
    """相邻 pass/fail 边界区间的中点补测候选（取区间内发布序列的中间版本）。"""
    ordered = sorted(tested, key=vkey)
    mids = []
    for a, b in itertools.pairwise(ordered):
        if tested[a] == tested[b] or tested[a] not in ("pass", "fail") or tested[b] not in ("pass", "fail"):
            continue
        between = [v for v in releases if vkey(a) < vkey(v) < vkey(b) and v not in tested]
        if between:
            mids.append(between[len(between) // 2])
    return mids


def cmd_run(args):
    if args.plan:
        plan = load_json(args.plan)
        pkg, version = plan["pkg"], plan["version"]
        matrix = load_json(args.matrix, {}) or {}
        cells = matrix.get("cells") or {}
        kit = plan.get("kit") or {}
        container = plan.get("container")
        probe = bool(plan.get("conformance"))
        conf_force = bool(plan.get("conformance_force"))
        tested = {}
        results = {}
        for sdk in plan["cells"]:
            key = f"{pkg}@{version}|{sdk}"
            cached = cells.get(key)
            cached_ok = bool(cached) and not plan.get("force")
            need_probe = probe and not cell_conformance_reusable(cached, kit.get("version"),
                                                                 conf_force)
            if cached_ok and not need_probe:
                tested[sdk] = cached["status"]
                continue
            r = run_cell(pkg, version, sdk, sdk_source=args.sdk_source,
                         cached=cached if cached_ok else None,
                         conformance=probe, container=container, kit=kit,
                         kit_source=getattr(args, "kit_source", None))
            results[sdk] = r
            tested[sdk] = r["status"]
            suffix = ""
            if r.get("conformance"):
                suffix = f" conformance={r['conformance']['status']}"
            print(f"{key} -> {r['status']} ({r['seconds']}s) "
                  f"{r['summary'][:120]}{suffix}")
        for _ in range(BISECT_MAX_DEPTH):
            mids = bisect_midpoints(tested, plan.get("releases") or [])
            if not mids:
                break
            for sdk in mids:
                r = run_cell(pkg, version, sdk, sdk_source=args.sdk_source)
                results[sdk] = r
                tested[sdk] = r["status"]
                print(f"{pkg}@{version}|{sdk} (bisect) -> {r['status']} {r['summary'][:120]}")
        write_json(args.out, {"pkg": pkg, "version": version, "cells": results})
    else:
        if not (args.pkg and args.pkg_version and args.sdk):
            raise SystemExit("single-cell mode requires --pkg/--pkg-version/--sdk")
        kit = {"version": getattr(args, "kit_version", None)}
        r = run_cell(args.pkg, args.pkg_version, args.sdk, sdk_source=args.sdk_source,
                     conformance=getattr(args, "conformance", False),
                     container=getattr(args, "container", None), kit=kit,
                     kit_source=getattr(args, "kit_source", None))
        write_json(args.out, {"pkg": args.pkg, "version": args.pkg_version,
                              "cells": {args.sdk: r}})
        suffix = ""
        if r.get("conformance"):
            suffix = f" conformance={r['conformance']['status']}"
        print(f"{args.pkg}@{args.pkg_version}|{args.sdk} -> {r['status']} "
              f"({r['seconds']}s) {r['summary']}{suffix}")


def cmd_storage(args):
    """真库存储一致性档：SDK 仓指定 ref 的 conformance 夹具 × 后端。

    夹具在 SDK 仓根 pytest 运行（``-o addopts=`` 清空仓内 addopts 与插件耦合，
    显式开 asyncio_mode）；缺 DSN 门控环境变量的后端不执行、记 ``skip(no-dsn:...)``。
    """
    started = time.monotonic()
    sdk_dir = Path(args.sdk_dir)
    result = {
        "sdk_column": args.sdk_column,
        "sdk_ref": args.sdk_ref,
        "status": "skip",
        "backends": {},
        "summary": "",
        "tested_at": now_iso(),
    }
    suite = sdk_dir / STORAGE_SUITE
    try:
        if not suite.is_file():
            result["summary"] = f"fixtures-missing at {args.sdk_ref}"
            return
        with tempfile.TemporaryDirectory(prefix="storage-conformance-") as td:
            td = Path(td)
            venv = td / ".venv"
            py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

            def sh(cmd, cwd=None, timeout=STORAGE_TIMEOUT):
                return subprocess.run(cmd, check=False, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace",
                                      timeout=timeout, cwd=str(cwd or td))

            r = sh(["uv", "venv", str(venv), "--python", "3.12"])
            if r.returncode != 0:
                result.update(status="fail", summary="venv: " + tail(r.stderr))
                return
            install = ["uv", "pip", "install", "--python", str(py), "-e", str(sdk_dir)]
            install.extend(spec.strip() for spec in (args.drivers or "").split(",")
                           if spec.strip())
            install.extend(["pytest>=7.0.0", "pytest-asyncio>=0.21.0"])
            r = sh(install)
            if r.returncode != 0:
                result.update(status="fail", summary="install: " + tail(r.stderr))
                return

            plan = storage_backend_plan(os.environ)
            details = []
            for backend, decision in plan.items():
                if decision != "run":
                    result["backends"][backend] = decision
                    details.append(f"{backend}:{decision}")
                    continue
                cmd = [str(py), "-m", "pytest", str(STORAGE_SUITE), "-q",
                       "-k", backend, "-o", "addopts=", "-o", "asyncio_mode=auto",
                       "-p", "no:cacheprovider"]
                try:
                    r = sh(cmd, cwd=sdk_dir)
                except subprocess.TimeoutExpired:
                    result["backends"][backend] = "fail"
                    details.append(f"{backend}:fail(timeout)")
                    continue
                status = "pass" if r.returncode == 0 else "fail"
                result["backends"][backend] = status
                detail = f"{backend}:{status}"
                if status == "fail":
                    detail += " (" + tail(r.stdout or r.stderr, 120).splitlines()[-1] + ")"
                details.append(detail)

            statuses = set(result["backends"].values())
            if "fail" in statuses:
                result["status"] = "fail"
            elif "pass" in statuses:
                result["status"] = "pass"
            else:
                result["status"] = "skip"
            result["summary"] = "; ".join(details)[:800]
    except Exception as e:  # noqa: BLE001 — 档位异常记入结果
        result.update(status="fail", summary=f"{type(e).__name__}: {e}"[:400])
    finally:
        result["seconds"] = round(time.monotonic() - started, 1)
        write_json(args.out, result)
        print(f"storage {args.sdk_ref} {result['status']} {result['summary'][:160]}")



def apply_declared_floor(cell, sdk, declared):
    """按包声明地板复核单格判定。

    SDK 版本低于包声明 ``min_sdk_version`` 且格失败属声明外预期，改记 ``n/a``
    （informational，summary 注 ``below-declared-floor``）；≥ 地板的失败维持
    ``fail``；通过格与无声明包原样返回。重复应用幂等。

    :param cell: 格结果字典（原地更新 ``status`` / ``summary``）
    :param sdk: 该格 SDK 版本
    :param declared: 包声明的最低 SDK 版本；None 表示无声明
    :return: 传入的格字典
    """
    if cell.get("status") != "fail" or not declared:
        return cell
    if vkey(sdk) >= vkey(declared):
        return cell
    summary = cell.get("summary") or ""
    if not summary.startswith(BELOW_FLOOR_TAG):
        cell["summary"] = f"{BELOW_FLOOR_TAG} ({sdk} < {declared}); {summary}"
    cell["status"] = "n/a"
    return cell


def _best_pass_run(tested, versions):
    """返回给定版本序列内最长的连续 pass 区间 (from, to)。"""
    best_from = best_to = None
    best_len = 0
    cur_from = None
    start_i = 0
    for i, v in enumerate(versions):
        if tested[v]["status"] == "pass":
            if cur_from is None:
                cur_from = v
                start_i = i
            if i - start_i + 1 > best_len:
                best_len = i - start_i + 1
                best_from, best_to = cur_from, v
        else:
            cur_from = None
    return best_from, best_to


def compute_spans(cells, pkg, version, declared):
    """按声明地板计算包的连续通过区间。

    ``contiguous_from`` / ``contiguous_to`` 只统计 ≥ 声明地板的格：低于地板的
    pass 不进区间、失败（n/a）不破坏区间。``declaration_mismatch`` 用全区间实测
    连续通过下界：声明地板高于该下界（即实测在声明外仍通过）时置 True，
    供 MIN_SDK 声明收敛参考。无声明时按全区间计算。

    :param cells: 全矩阵格字典（键 ``pkg@version|sdk``）
    :param pkg: 包名
    :param version: 包版本
    :param declared: 包声明的最低 SDK 版本；None 表示无声明
    :return: span 字典；该包版本无格时返回 None
    """
    prefix = f"{pkg}@{version}|"
    tested = {k[len(prefix):]: c for k, c in cells.items() if k.startswith(prefix)}
    if not tested:
        return None
    ordered = sorted(tested, key=vkey)
    scoped = [v for v in ordered if not (declared and vkey(v) < vkey(declared))]
    contiguous_from, contiguous_to = _best_pass_run(tested, scoped)
    pass_floor, _ = _best_pass_run(tested, ordered)
    mismatch = bool(declared and pass_floor and vkey(declared) > vkey(pass_floor))
    return {
        "min_tested": ordered[0],
        "max_tested": ordered[-1],
        "contiguous_from": contiguous_from,
        "contiguous_to": contiguous_to,
        "declared_min": declared,
        "declaration_mismatch": mismatch,
    }


def apply_span_note(pkg, span, cells, version):
    """最新列仍红且包在 SPAN_NOTES 中登记时，把根因备注附加到 span。"""
    latest = span.get("max_tested")
    cell = cells.get(f"{pkg}@{version}|{latest}") or {}
    note = SPAN_NOTES.get(pkg)
    if note and cell.get("status") == "fail":
        span.update(note)
    return span


def cmd_aggregate(args):
    matrix = load_json(args.matrix, {}) or {}
    detect = load_json(args.detect, {}) or {}
    cells = dict(matrix.get("cells") or {})
    columns = set(matrix.get("sdk_columns") or [])
    packages = dict(matrix.get("packages") or {})

    results_dir = Path(args.results_dir)
    for path in sorted(results_dir.glob("*.json")):
        data = load_json(path, {})
        pkg, version = data.get("pkg"), data.get("version")
        for sdk, cell in (data.get("cells") or {}).items():
            key = f"{pkg}@{version}|{sdk}"
            merged = {
                "status": cell["status"],
                "summary": cell.get("summary", ""),
                "seconds": cell.get("seconds", 0),
                "tested_at": cell.get("tested_at", now_iso()),
            }
            # conformance 字段并入格；本轮未测则沿用既有结果
            if isinstance(cell.get("conformance"), dict):
                merged["conformance"] = cell["conformance"]
            elif isinstance((cells.get(key) or {}).get("conformance"), dict):
                merged["conformance"] = cells[key]["conformance"]
            cells[key] = merged
            columns.add(sdk)

    for pkg, info in (detect.get("packages") or {}).items():
        packages[pkg] = {
            "version": info["version"],
            "upload_time": info.get("upload_time"),
            "min_sdk_version": info.get("min_sdk_version"),
            "container": info.get("container"),
        }
    columns.update(detect.get("new_sdk_versions") or [])

    # 声明地板以 packages.json 为准；矩阵 packages 段同步镜像，格判定再按包复核
    floors = {}
    for pkg, meta in read_packages(args.packages_json).items():
        if meta.get("min_sdk_version"):
            floors[pkg] = meta["min_sdk_version"]
    for pkg, floor in floors.items():
        if pkg in packages:
            packages[pkg]["min_sdk_version"] = floor
    for key, cell in cells.items():
        pkg = key.split("@", 1)[0]
        declared = floors.get(pkg) or (packages.get(pkg) or {}).get("min_sdk_version")
        apply_declared_floor(cell, key.rsplit("|", 1)[-1], declared)

    # storage 真库档结果并入驱动格（按 SDK 列匹配当前驱动版本格）
    storage_dir = getattr(args, "storage_dir", "") or ""
    if storage_dir and Path(storage_dir).is_dir():
        drivers = {p: m for p, m in packages.items()
                   if m.get("container") == "drivers"}
        for path in sorted(Path(storage_dir).glob("*.json")):
            data = load_json(path, {})
            column = data.get("sdk_column")
            if not column:
                continue
            for pkg, meta in drivers.items():
                key = f"{pkg}@{meta['version']}|{column}"
                if key in cells:
                    cells[key]["storage"] = {
                        field: data.get(field)
                        for field in ("status", "backends", "summary",
                                      "sdk_ref", "tested_at")
                    }

    spans = dict(matrix.get("spans") or {})
    for pkg, info in packages.items():
        span = compute_spans(cells, pkg, info["version"], info.get("min_sdk_version"))
        if span:
            spans[pkg] = apply_span_note(pkg, span, cells, info["version"])

    out = {
        "updated": now_iso(),
        "sdk_columns": sorted(columns, key=vkey),
        "cells": {k: cells[k] for k in sorted(cells)},
        "spans": {k: spans[k] for k in sorted(spans)},
        "packages": {k: packages[k] for k in sorted(packages)},
    }
    write_json(args.out, out)
    mismatched = [p for p, s in spans.items() if s.get("declaration_mismatch")]
    na = sum(1 for c in out["cells"].values() if c.get("status") == "n/a")
    red = sum(1 for c in out["cells"].values() if c.get("status") == "fail")
    conf = {s: 0 for s in CONFORMANCE_STATUSES}
    for cell in out["cells"].values():
        status = (cell.get("conformance") or {}).get("status")
        if status in conf:
            conf[status] += 1
    stor = {"pass": 0, "fail": 0, "skip": 0}
    for cell in out["cells"].values():
        status = (cell.get("storage") or {}).get("status")
        if status in stor:
            stor[status] += 1
    print(f"cells={len(out['cells'])} columns={len(out['sdk_columns'])} "
          f"n/a={na} fail={red} declaration_mismatch={mismatched} "
          f"conformance={conf} storage={stor}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("detect", help="探测包/SDK 变更与分层档位")
    p.add_argument("--packages-json", default="packages.json")
    p.add_argument("--matrix", default="compat-matrix.json")
    p.add_argument("--full", action="store_true")
    p.add_argument("--packages", default="")
    p.add_argument("--tier", default="auto",
                   choices=("auto", "smoke", "weekly", "conformance", "storage", "all"),
                   help="auto=变更驱动；smoke=仅每日档；all=全量 conformance+storage；"
                        "conformance/storage=单档刷新")
    p.add_argument("--conformance-force", action="store_true",
                   help="忽略 kit 版本缓存强制重跑契约断言")
    p.add_argument("--out", default="detect.json")
    p.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    p.set_defaults(fn=cmd_detect)

    p = sub.add_parser("sample", help="生成单包 SDK 采样轴")
    p.add_argument("--detect", default="detect.json")
    p.add_argument("--matrix", default="compat-matrix.json")
    p.add_argument("--pkg", required=True)
    p.add_argument("--out", default="cells.json")
    p.set_defaults(fn=cmd_sample)

    p = sub.add_parser("run", help="执行单格或整包计划（含二分补点）")
    p.add_argument("--plan")
    p.add_argument("--matrix", default="compat-matrix.json")
    p.add_argument("--pkg")
    p.add_argument("--pkg-version")
    p.add_argument("--sdk")
    p.add_argument("--sdk-source", help="SDK 本地源码路径（dev 未上 PyPI 时替代 ErisPulse==<sdk>）")
    p.add_argument("--conformance", action="store_true",
                   help="单格模式附跑契约断言（计划模式由 plan 决定）")
    p.add_argument("--container", help="单格模式容器类型（adapters/modules）")
    p.add_argument("--kit-version", help="单格模式 ErisPulse-Testing 版本")
    p.add_argument("--kit-source", help="本地 ErisPulse-Testing 源码路径（替代 PyPI 安装）")
    p.add_argument("--out", default="result.json")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("storage", help="真库存储一致性夹具（SDK 仓 ref × 后端）")
    p.add_argument("--sdk-dir", required=True, help="SDK 仓 checkout 目录")
    p.add_argument("--sdk-column", required=True, help="对应矩阵 SDK 列（版本号）")
    p.add_argument("--sdk-ref", required=True, help="SDK 仓 checkout ref（tag 或分支）")
    p.add_argument("--drivers", default="", help="逗号分隔驱动安装项（pkg==ver）")
    p.add_argument("--out", default="storage.json")
    p.set_defaults(fn=cmd_storage)

    p = sub.add_parser("aggregate", help="合并格结果并计算 spans")
    p.add_argument("--detect", default="detect.json")
    p.add_argument("--matrix", default="compat-matrix.json")
    p.add_argument("--packages-json", default="packages.json")
    p.add_argument("--results-dir", default="results")
    p.add_argument("--storage-dir", default="", help="storage 档结果目录（可缺省）")
    p.add_argument("--out", default="compat-matrix.json")
    p.set_defaults(fn=cmd_aggregate)

    args = parser.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
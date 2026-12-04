#!/usr/bin/env python3
"""把 V3 插件声明的测试依赖安装到宿主测试解释器。

Plugin Gate 的测试环境只同步 MoviePilot 后端依赖，不读取各插件的
pyproject.toml；插件测试一旦导入 curl_cffi、cryptography 等可选依赖就会
直接失败。本脚本按清单声明的 dependency-gate.platforms 过滤当前平台后
安装依赖，既补齐测试所需，又不把仅限特定平台的依赖强装到其它平台。
"""

from __future__ import annotations

import argparse
import platform
import subprocess
import sys
from pathlib import Path

import tomllib

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
V3_ROOT = REPO_ROOT / "plugins.v3"

# 与 check_v3_dependency_install.SUPPORTED_PLATFORMS 保持同一套平台标识。
PLATFORM_BY_SYSTEM = {
    ("linux", "x86_64"): "linux-x64",
    ("linux", "amd64"): "linux-x64",
    ("linux", "aarch64"): "linux-arm64",
    ("linux", "arm64"): "linux-arm64",
    ("darwin", "x86_64"): "macos-x64",
    ("darwin", "arm64"): "macos-arm64",
    ("win32", "amd64"): "windows-x64",
    ("win32", "x86_64"): "windows-x64",
}


def _gate_module():
    """按文件路径导入依赖门禁脚本，复用其清单发现与平台解析。"""
    if str(SCRIPT_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPT_DIR))
    import check_v3_dependency_install

    return check_v3_dependency_install


def current_platform(system: str | None = None, machine: str | None = None) -> str:
    """把运行环境映射为依赖门禁使用的平台标识。

    :param system: 覆盖 sys.platform，便于测试
    :param machine: 覆盖 platform.machine()，便于测试
    :return: 形如 linux-x64 的平台标识
    :raises ValueError: 当前平台不在依赖门禁支持范围内
    """
    key = (system or sys.platform, (machine or platform.machine()).lower())
    try:
        return PLATFORM_BY_SYSTEM[key]
    except KeyError:
        raise ValueError(f"当前平台不在 V3 依赖门禁支持范围内：{key[0]}/{key[1]}") from None


def manifest_dependencies(manifest: Path) -> list[str]:
    """读取清单声明的运行时依赖。"""
    with manifest.open("rb") as file_obj:
        document = tomllib.load(file_obj)
    dependencies = document.get("project", {}).get("dependencies", [])
    if not isinstance(dependencies, list) or not all(
        isinstance(item, str) for item in dependencies
    ):
        raise ValueError(f"{manifest} 的 project.dependencies 必须是字符串列表")
    return [item.strip() for item in dependencies if item.strip()]


def collect_dependencies(root: Path = V3_ROOT, target_platform: str | None = None) -> list[str]:
    """汇总当前平台需要安装的依赖，保持清单顺序并去重。

    :param root: 插件清单根目录
    :param target_platform: 覆盖目标平台，便于测试
    :return: 去重后的依赖声明
    """
    gate = _gate_module()
    target = target_platform or current_platform()
    collected: list[str] = []
    for manifest in gate.discover_manifests(root):
        if target not in gate.manifest_platforms(manifest):
            continue
        for dependency in manifest_dependencies(manifest):
            if dependency not in collected:
                collected.append(dependency)
    return collected


def install_dependencies(
    dependencies: list[str],
    python: Path,
    *,
    uv: str = "uv",
    dry_run: bool = False,
) -> None:
    """把依赖安装到指定解释器。

    :param dependencies: 依赖声明
    :param python: 目标解释器路径
    :param uv: uv 可执行文件
    :param dry_run: 只打印将要执行的命令
    """
    if not dependencies:
        print("没有需要在当前平台安装的 V3 插件依赖")
        return
    command = [uv, "pip", "install", "--python", str(python), *dependencies]
    print("安装 V3 插件测试依赖：" + " ".join(dependencies))
    if dry_run:
        print("dry-run：" + " ".join(command))
        return
    subprocess.run(command, check=True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(description="安装 V3 插件声明的测试依赖")
    parser.add_argument("--python", type=Path, required=True, help="目标解释器路径")
    parser.add_argument("--root", type=Path, default=V3_ROOT, help="插件清单根目录")
    parser.add_argument("--platform", help="覆盖自动识别的平台标识")
    parser.add_argument("--uv", default="uv", help="uv 可执行文件")
    parser.add_argument("--dry-run", action="store_true", help="只打印命令，不实际安装")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """执行安装，返回进程退出码。"""
    args = parse_args(argv)
    dependencies = collect_dependencies(args.root, args.platform)
    install_dependencies(
        dependencies,
        args.python,
        uv=args.uv,
        dry_run=args.dry_run,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

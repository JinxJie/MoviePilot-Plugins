"""Plugin Gate 测试依赖安装脚本的回归测试。"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SCRIPT = REPO_ROOT / "scripts/install_v3_test_dependencies.py"
PR_WORKFLOW = REPO_ROOT / ".github/workflows/plugin-gate.yml"


def _load_module():
    """按文件路径导入测试依赖安装脚本。"""
    spec = importlib.util.spec_from_file_location(
        "install_v3_test_dependencies",
        INSTALL_SCRIPT,
    )
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_manifest(root: Path, name: str, dependencies: str, platforms: str | None = None) -> Path:
    """在临时仓库写入最小 V3 清单。"""
    directory = root / name
    directory.mkdir(parents=True)
    manifest = directory / "pyproject.toml"
    body = (
        "[project]\n"
        f'name = "moviepilot-plugin-{name}"\n'
        'dynamic = ["version"]\n'
        f"dependencies = [{dependencies}]\n"
    )
    if platforms is not None:
        body += f'\n[tool.moviepilot.dependency-gate]\nplatforms = [{platforms}]\n'
    manifest.write_text(body, encoding="utf-8")
    return manifest


@pytest.mark.parametrize(
    "system,machine,expected",
    [
        ("linux", "x86_64", "linux-x64"),
        ("linux", "aarch64", "linux-arm64"),
        ("darwin", "arm64", "macos-arm64"),
        ("darwin", "x86_64", "macos-x64"),
        ("win32", "AMD64", "windows-x64"),
    ],
)
def test_current_platform_maps_gate_identifiers(system, machine, expected):
    """运行环境必须映射到依赖门禁使用的平台标识。"""
    module = _load_module()

    assert module.current_platform(system, machine) == expected


def test_unknown_platform_fails_instead_of_installing_everything():
    """未支持的平台必须报错，不能退化为安装全部依赖。"""
    module = _load_module()

    with pytest.raises(ValueError, match="不在 V3 依赖门禁支持范围内"):
        module.current_platform("win32", "arm64")


def test_collect_dependencies_filters_by_platform_and_keeps_order(tmp_path: Path):
    """只收集当前平台声明支持的依赖，并按清单顺序去重。"""
    module = _load_module()
    _write_manifest(tmp_path, "alpha", '"shared>=1", "only-linux>=2"', platforms='"linux-x64"')
    _write_manifest(tmp_path, "beta", '"shared>=1"')
    _write_manifest(tmp_path, "gamma", '"mac-only>=3"', platforms='"macos-arm64"')

    linux = module.collect_dependencies(tmp_path, "linux-x64")
    windows = module.collect_dependencies(tmp_path, "windows-x64")

    assert linux == ["shared>=1", "only-linux>=2"]
    assert windows == ["shared>=1"]


def test_repository_dependencies_resolve_for_supported_platforms():
    """仓库内清单在任一支持平台都必须可解析且包含 curl_cffi。"""
    module = _load_module()

    for target in ("linux-x64", "macos-arm64", "windows-x64"):
        dependencies = module.collect_dependencies(module.V3_ROOT, target)
        assert any(item.startswith("curl_cffi") for item in dependencies)


def test_dry_run_prints_command_without_invoking_uv(capsys):
    """dry-run 只输出计划安装的命令，不实际调用 uv。"""
    module = _load_module()
    python = Path("/tmp/venv/bin/python")

    module.install_dependencies(
        ["curl_cffi>=0.7.0", "cryptography>=41.0.0"],
        python,
        uv="uv-test",
        dry_run=True,
    )

    output = capsys.readouterr().out
    assert f"uv-test pip install --python {python}" in output
    assert "curl_cffi>=0.7.0" in output and "cryptography>=41.0.0" in output


def test_empty_dependency_list_is_a_no_op(capsys):
    """没有依赖时不得调用安装命令。"""
    module = _load_module()

    module.install_dependencies([], Path("/tmp/venv/bin/python"), dry_run=False)

    assert "没有需要" in capsys.readouterr().out


def test_pr_workflow_installs_plugin_dependencies_before_tests():
    """Plugin Gate 必须先装插件依赖，再运行 V3 测试。"""
    workflow = PR_WORKFLOW.read_text(encoding="utf-8")

    install = workflow.index("Install V3 plugin test dependencies")
    run = workflow.index("Run V3 plugin tests")
    assert install < run
    assert "scripts/install_v3_test_dependencies.py" in workflow


def test_script_entrypoint_reports_no_dependencies(tmp_path: Path):
    """脚本可作为 CI 入口执行，并在空清单下正常退出。"""
    (tmp_path / "plugins.v3").mkdir()
    result = subprocess.run(
        [
            sys.executable,
            str(INSTALL_SCRIPT),
            "--python",
            str(tmp_path / "python"),
            "--root",
            str(tmp_path / "plugins.v3"),
            "--platform",
            "linux-x64",
        ],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "没有需要" in result.stdout

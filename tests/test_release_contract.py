"""Contract tests verifying release invariants, version sync, licenses, and dependency boundaries."""

from __future__ import annotations

import os
import re
import socket

import pytest
from _harness import NetworkBlockError, allow_network

from core.paths import LOCAL_VERSION, resource_path

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))


def test_version_matches_pyproject() -> None:
    """LOCAL_VERSION in core/paths.py must match version declared in pyproject.toml."""
    pyproject_path = os.path.join(REPO_ROOT, "pyproject.toml")
    with open(pyproject_path, encoding="utf-8") as f:
        content = f.read()

    match = re.search(r'version\s*=\s*"([^"]+)"', content)
    assert match is not None, "version not found in pyproject.toml"
    pyproject_version = match.group(1)

    clean_local_version = LOCAL_VERSION.removeprefix("v")
    assert clean_local_version == pyproject_version, (
        f"LOCAL_VERSION ({LOCAL_VERSION}) does not match pyproject.toml ({pyproject_version})"
    )


def test_changelog_heading_matches_version() -> None:
    """CHANGELOG.md must contain a released section heading matching the current version."""
    changelog_path = os.path.join(REPO_ROOT, "CHANGELOG.md")
    with open(changelog_path, encoding="utf-8") as f:
        content = f.read()

    clean_version = LOCAL_VERSION.removeprefix("v")
    pattern = rf"##\s+\[v?{re.escape(clean_version)}\]"
    match = re.search(pattern, content)
    assert match is not None, (
        f"CHANGELOG.md must contain section heading '## [{clean_version}]'"
    )


def test_workflow_nuitka_flags() -> None:
    """Release workflow Nuitka command must prune QtNetwork and tls plugins."""
    workflow_path = os.path.join(
        REPO_ROOT, ".github", "workflows", "ymu_manual_release.yaml"
    )
    with open(workflow_path, encoding="utf-8") as f:
        content = f.read()

    assert "--noinclude-dlls=*Qt6Network*" in content
    assert "--noinclude-qt-plugins=tls" in content
    assert "--nofollow-import-to=PySide6.QtNetwork" in content


def test_builds_do_not_import_from_the_exe_folder() -> None:
    """Without safe_path a file such as fcntl.py next to YMU.exe runs, also elevated."""
    for path in (".github/workflows/ymu_manual_release.yaml", "README.md"):
        with open(os.path.join(REPO_ROOT, path), encoding="utf-8") as f:
            commands = [line for line in f if "-m nuitka --onefile" in line]
        assert commands, path
        assert all("--python-flag=safe_path" in line for line in commands), path


def test_no_forbidden_dependencies() -> None:
    """pyproject.toml must not depend on pyinjector, psutil, or pywin32."""
    pyproject_path = os.path.join(REPO_ROOT, "pyproject.toml")
    with open(pyproject_path, encoding="utf-8") as f:
        content = f.read()

    for dep in ("pyinjector", "psutil", "pywin32"):
        assert dep not in content.lower(), (
            f"Forbidden dependency '{dep}' found in pyproject.toml"
        )


def test_no_forbidden_imports_in_src() -> None:
    """Source tree under src/ must not import pyinjector, psutil, or win32gui/win32api."""
    src_dir = os.path.join(REPO_ROOT, "src")
    forbidden = (
        "pyinjector",
        "psutil",
        "win32gui",
        "win32api",
        "win32con",
        "win32process",
    )

    for root, _, files in os.walk(src_dir):
        for file in files:
            if file.endswith(".py"):
                full_path = os.path.join(root, file)
                with open(full_path, encoding="utf-8", errors="replace") as f:
                    code = f.read()
                for f_mod in forbidden:
                    assert f"import {f_mod}" not in code, (
                        f"Forbidden import '{f_mod}' found in {full_path}"
                    )
                    assert f"from {f_mod}" not in code, (
                        f"Forbidden import '{f_mod}' found in {full_path}"
                    )


def test_no_powershell_encodedcommand_in_src() -> None:
    """Source tree must not spawn hidden PowerShell -EncodedCommand helpers."""
    src_dir = os.path.join(REPO_ROOT, "src")
    for root, _, files in os.walk(src_dir):
        for file in files:
            if file.endswith(".py"):
                full_path = os.path.join(root, file)
                with open(full_path, encoding="utf-8", errors="replace") as f:
                    lowered = f.read().lower()
                assert "powershell.exe" not in lowered, (
                    f"Forbidden 'powershell.exe' reference found in {full_path}"
                )
                assert "-encodedcommand" not in lowered, (
                    f"Forbidden '-EncodedCommand' flag found in {full_path}"
                )


def test_network_tripwire_active() -> None:
    """Test harness must block real outbound network requests unless explicitly allowed."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        with pytest.raises(NetworkBlockError):
            s.connect(("example.com", 80))

        with allow_network():
            try:
                s.connect(("127.0.0.1", 65534))
            except (ConnectionRefusedError, OSError):
                pass
            except NetworkBlockError:
                pytest.fail(
                    "NetworkBlockError raised when network was explicitly allowed"
                )


def test_license_files_present() -> None:
    """Required third-party notice and license texts must exist on disk."""
    notices = os.path.join(REPO_ROOT, "THIRD-PARTY-NOTICES.md")
    assert os.path.isfile(notices), "THIRD-PARTY-NOTICES.md must exist at repo root"
    with open(notices, encoding="utf-8") as f:
        text = f.read()
    assert "PySide6" in text
    assert "shiboken6" in text
    assert "Rubik" in text
    assert "Lucide" in text
    assert "Requests" in text
    assert "urllib3" in text
    assert "charset-normalizer" in text
    assert "idna" in text
    assert "certifi" in text

    expected_licenses = (
        "assets/licenses/LICENSE-LGPL-3.0.txt",
        "assets/licenses/LGPL-INSTALL.txt",
        "assets/fonts/OFL.txt",
        "assets/licenses/LICENSE-ISC.txt",
        "assets/licenses/LICENSE-APACHE-2.0.txt",
        "assets/licenses/LICENSE-GPL-2.0.txt",
        "assets/licenses/LICENSE-POLYFORM-SHIELD.md",
    )
    for rel in expected_licenses:
        path = resource_path(rel)
        assert os.path.isfile(path), f"Missing bundled license file: {rel}"

    with (
        open(os.path.join(REPO_ROOT, "LICENSE.md"), "rb") as root_f,
        open(
            resource_path("assets/licenses/LICENSE-POLYFORM-SHIELD.md"), "rb"
        ) as bundled_f,
    ):
        assert root_f.read() == bundled_f.read(), (
            "LICENSE.md and bundled LICENSE-POLYFORM-SHIELD.md must stay byte-identical"
        )


def test_nuitka_workflow_includes_license_data_files() -> None:
    """Release workflow must bundle assets (including licenses), avoid redundant --standalone, and attach THIRD-PARTY-NOTICES.md."""
    wf_path = os.path.join(REPO_ROOT, ".github", "workflows", "ymu_manual_release.yaml")
    with open(wf_path, encoding="utf-8") as f:
        wf = f.read()
    assert "--include-data-dir=src/assets=assets" in wf
    assert "--onefile" in wf
    assert "--standalone" not in wf
    assert "THIRD-PARTY-NOTICES.md" in wf


def test_release_workflow_supply_chain_invariants() -> None:
    """Releases come from main, on pinned tools, and carry a provenance attestation."""
    wf_path = os.path.join(REPO_ROOT, ".github", "workflows", "ymu_manual_release.yaml")
    with open(wf_path, encoding="utf-8") as f:
        wf = f.read()

    assert "windows-latest" not in wf
    assert "--assume-yes-for-downloads" not in wf
    assert "actions/attest@" in wf
    assert "attestations: write" in wf
    assert "target_commitish: ${{ github.sha }}" in wf
    before_publish, publish_job = wf.split("\n  publish_release:\n")
    assert "write" not in re.findall(
        r"^      [a-z-]+: (\w+)$", before_publish, re.MULTILINE
    )
    assert publish_job.startswith(
        "    if: github.ref == 'refs/heads/main' && !inputs.dry_run\n"
    )
    for action in re.findall(r"uses: (\S+)", wf):
        assert re.search(r"@[0-9a-f]{40}$", action), f"Action not pinned: {action}"


def test_release_build_depends_on_test_suite() -> None:
    """The checks job runs the test suite, and the build job waits for it."""
    wf_path = os.path.join(REPO_ROOT, ".github", "workflows", "ymu_manual_release.yaml")
    with open(wf_path, encoding="utf-8") as f:
        wf = f.read()

    checks_job, build_job = wf.split("\n  build:\n")
    assert "        run: uv run pytest -q\n" in checks_job
    assert "\n    needs: checks\n" in build_job


def test_release_workflow_publishes_only_on_request() -> None:
    """Dry run is the default, and tagging, attesting and releasing stay in the publish job."""
    wf_path = os.path.join(REPO_ROOT, ".github", "workflows", "ymu_manual_release.yaml")
    with open(wf_path, encoding="utf-8") as f:
        wf = f.read()

    assert re.search(
        r"\n      dry_run:\n(?:        .+\n)*?        type: boolean\n        default: true\n",
        wf,
    )
    before_publish = wf.split("\n  publish_release:\n")[0]
    for publishing_action in ("softprops/action-gh-release@", "actions/attest@"):
        assert publishing_action in wf
        assert publishing_action not in before_publish


def test_no_win32_injection_apis_in_python_src() -> None:
    """Remote-injection Win32 APIs must remain isolated in native/_ymu_inject.c."""
    forbidden = (
        "VirtualAllocEx",
        "VirtualFreeEx",
        "WriteProcessMemory",
        "CreateRemoteThread",
        "GetProcAddress",
        "LoadLibraryW",
    )
    src_dir = os.path.join(REPO_ROOT, "src")
    for root, _, files in os.walk(src_dir):
        for file in files:
            if file.endswith(".py"):
                full_path = os.path.join(root, file)
                with open(full_path, encoding="utf-8", errors="replace") as f:
                    content = f.read()
                for token in forbidden:
                    assert token not in content, (
                        f"Forbidden injection API '{token}' found in {full_path}"
                    )


def test_native_injection_extension_artifacts_present() -> None:
    """Native C extension source, stub, and setuptools build config must be present."""
    assert os.path.isfile(os.path.join(REPO_ROOT, "native", "_ymu_inject.c"))
    assert os.path.isfile(os.path.join(REPO_ROOT, "setup.py"))
    assert os.path.isfile(
        os.path.join(REPO_ROOT, "src", "core", "win32", "_ymu_inject.pyi")
    )
    with open(os.path.join(REPO_ROOT, "pyproject.toml"), encoding="utf-8") as f:
        pyproject = f.read()
    assert "setuptools.build_meta" in pyproject


def test_c_toolchain_strictness_config() -> None:
    """Native C extension must enforce strict compiler, analyzer, and formatter configs."""
    assert os.path.isfile(os.path.join(REPO_ROOT, ".clang-format"))
    assert os.path.isfile(os.path.join(REPO_ROOT, ".clang-tidy"))

    with open(os.path.join(REPO_ROOT, ".clang-format"), encoding="utf-8") as f:
        clang_format = f.read()
    assert "Standard: Latest" in clang_format
    assert "SortIncludes: Never" in clang_format

    with open(os.path.join(REPO_ROOT, ".clang-tidy"), encoding="utf-8") as f:
        clang_tidy = f.read()
    assert "WarningsAsErrors: '*'" in clang_tidy

    with open(os.path.join(REPO_ROOT, "setup.py"), encoding="utf-8") as f:
        setup_src = f.read()
    for flag in (
        "/W4",
        "/WX",
        "/std:c17",
        "/permissive-",
        "/sdl",
        "/guard:cf",
        "/analyze",
        "/GUARD:CF",
    ):
        assert flag in setup_src, f"Missing strict C flag {flag!r} in setup.py"

    with open(
        os.path.join(REPO_ROOT, ".githooks", "pre-commit"), encoding="utf-8"
    ) as f:
        pre_commit = f.read()
    assert "setup.py build_ext" in pre_commit

    wf_path = os.path.join(REPO_ROOT, ".github", "workflows", "ymu_manual_release.yaml")
    with open(wf_path, encoding="utf-8") as f:
        wf = f.read()
    assert "setup.py build_ext" in wf

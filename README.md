# YimMenuUpdater (YMU)

The modern, all-in-one launchpad for YimMenu. **Always updated, always ready.**

<div align="center">

[![Latest Release](https://img.shields.io/github/v/release/NiiV3AU/YMU?style=for-the-badge&logo=github&logoColor=white&labelColor=181717&color=gray)](https://github.com/NiiV3AU/YMU/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/NiiV3AU/YMU/YMU.exe?style=for-the-badge&logo=github&logoColor=white&labelColor=181717&color=gray)](https://github.com/NiiV3AU/YMU/releases)
[![Changelog](https://img.shields.io/badge/Changelog-CHANGELOG.md-gray?style=for-the-badge&logo=markdown&logoColor=white&labelColor=181717)](CHANGELOG.md)
<br>
[![Website](https://img.shields.io/badge/Website-ymu.pages.dev-gray?style=for-the-badge&logo=cloudflare&logoColor=white&labelColor=F38020)](https://ymu.pages.dev/)
[![VirusTotal Scan](https://img.shields.io/badge/VirusTotal-View_Scan_Report-gray?style=for-the-badge&logo=virustotal&logoColor=white&labelColor=394EFF)](https://www.virustotal.com/gui/file/f3b786e83e1c4a89a7ff67c8bfe496ae5685d69bcd28ecc0c9c2e8c18cccff50)

![YMU Showcase](https://github.com/user-attachments/assets/a017affb-f48f-44fe-be75-222d2e3477dc?raw=true)

</div>

[YMU](https://ymu.pages.dev/) is a sleek and powerful launcher for YimMenu that handles everything for you. From downloading the latest DLLs to injecting them into the game, YMU ensures a stable and seamless experience with a clean and intuitive user interface.

---

## ✨ Features

- **Dual-Edition Support:** Seamlessly switch between GTA V Legacy (YimMenu) and Enhanced (YimMenuV2) with instant auto-detection.
- **Automated DLL Management:** Download and update YimMenu with a single click, protected by SHA-256 integrity verification.
- **Smart Safety Checks:** Automatic 64-bit architecture validation and non-blocking BattlEye service detection with clear risk guidance.
- **Integrated Game Launcher:** Start GTA V directly via Steam, Epic Games, Rockstar Games Launcher, or a custom directory.
- **Native Injection Engine:** High-performance native 64-bit C extension (`core.win32._ymu_inject`) with UTF-16 (`LoadLibraryW`) path handling and in-memory module verification.
- **Lua Script Manager:** Easily enable, disable, and organize scripts on the fly, with direct access to scripts folders and auto-reload settings.
- **Multi-Language Support:** Available in 16 languages with over-the-air translation updates directly within the app.
- **Modern UI/UX:** A clean, responsive interface featuring both dark and light modes, fluid transitions, and full RTL layout support.

---

## 🛡️ Safety & Transparency

- **Full source, in the open:** Every line of YMU lives here on GitHub. Don't just trust it; read it, or build the `.exe` yourself and compare.
- **Verified downloads:** YMU fetches the DLLs only from [`Mr-X-GTA/YimMenu`](https://github.com/Mr-X-GTA/YimMenu) (Legacy, a maintained fork of the original project) and [`YimMenu/YimMenuV2`](https://github.com/YimMenu/YimMenuV2) (Enhanced), and verifies each download's SHA-256 against published checksums when provided by upstream releases.
- **Verifiable builds:** Starting with v1.2.1, releases carry a signed GitHub attestation. `gh attestation verify YMU.exe --repo NiiV3AU/YMU` proves that the file was built by this repository's workflow.
- **Microsoft SmartScreen:** Because YMU isn't code-signed, a fresh release may trigger a SmartScreen prompt until it builds up enough reputation. You can always cross-check the published `YMU.exe` hash against its VirusTotal report.

> [!WARNING]
> **On third-party menus:** A matching checksum proves you received exactly what the publisher posted. It cannot prove that the publisher's source is, and forever stays, safe. YimMenu is a separate project, and a compromised upstream or supply-chain attack is outside YMU's control. Use mods at your own risk.

---

## 🚀 Getting Started

Download and run `YMU.exe` directly from the latest release. No installer required.

| [Download YMU.exe (Latest Release)](https://github.com/NiiV3AU/YMU/releases/latest) |
| :---------------------------------------------------------------------------------: |

---

## 🖼️ Screenshots

### Dark Theme

<div align="center">
  <img src="screenshots/Download.webp" alt="YMU Dark Theme: Download" width="32%"/>
  <img src="screenshots/Inject.webp" alt="YMU Dark Theme: Inject" width="32%"/>
  <img src="screenshots/Settings.webp" alt="YMU Dark Theme: Settings" width="32%"/>
</div>

### Light Theme

<div align="center">
  <img src="screenshots/Download_Light.webp" alt="YMU Light Theme: Download" width="32%"/>
  <img src="screenshots/Inject_Light.webp" alt="YMU Light Theme: Inject" width="32%"/>
  <img src="screenshots/Settings_Light.webp" alt="YMU Light Theme: Settings" width="32%"/>
</div>

---

## 🖼️ Project Evolution

<details>
<summary><b>A visual look back at earlier versions (v1.0.0 – v1.0.9)</b></summary>

> For the complete, chronological release history and technical change notes, see **[CHANGELOG.md](CHANGELOG.md)**.

### v1.0.9

<div align="center">
  <img src="https://github.com/user-attachments/assets/a8298b7d-ee3b-4314-a1f8-4a005c23f2f6" alt="YMU v1.0.9" width="32%"/>
</div>

### v1.0.3

<div align="center">
  <img src="https://github.com/NiiV3AU/YMU/assets/86131759/5cf46352-0bdb-442f-b1fa-951d3ba1d35b" alt="YMU v1.0.3 Download/Update Tab" width="32%"/>
  <img src="https://github.com/NiiV3AU/YMU/assets/86131759/f717a2b8-b9c6-4225-ad05-b9d3ff1204e3" alt="YMU v1.0.3 Inject Tab" width="32%"/>
  <img src="https://github.com/NiiV3AU/YMU/assets/86131759/07c4c61d-41a2-47f7-9256-f81337b8512d" alt="YMU v1.0.3 Settings Tab" width="32%"/>
</div>

### v1.0.2

<div align="center">
  <img src="https://github.com/NiiV3AU/YMU/assets/86131759/2f138a6a-21be-4cde-9a10-4057b186302b" alt="YMU v1.0.2 Download/Update Tab" width="22%"/>
  <img src="https://github.com/NiiV3AU/YMU/assets/86131759/5b4b05f5-90c7-42d4-9c58-791a71b48cdb" alt="YMU v1.0.2 Inject Tab" width="22%"/>
</div>

### v1.0.1

<div align="center">
  <img src="https://github.com/NiiV3AU/YMU/assets/86131759/b14342a3-af81-4da0-b863-df2e264bce5f" alt="YMU v1.0.1 Download Tab" width="24%"/>
  <img src="https://github.com/NiiV3AU/YMU/assets/86131759/86a307f0-8b8f-4b8a-931d-fa855a70c365" alt="YMU v1.0.1 Update Tab" width="24%"/>
  <img src="https://github.com/NiiV3AU/YMU/assets/86131759/60834c8d-1c4e-42e6-90a5-062c0e8f9546" alt="YMU v1.0.1 SHA256 Tab" width="24%"/>
  <img src="https://github.com/NiiV3AU/YMU/assets/86131759/b16bedc6-ca12-4d0e-9c96-ec9e73f1c978" alt="YMU v1.0.1 Inject Tab" width="24%"/>
</div>

### v1.0.0

<div align="center">
  <img src="https://github.com/NiiV3AU/YMU/assets/86131759/6d1635a2-0596-445d-bcad-752cf6c0f904" alt="YMU v1.0.0 Download/Update Tab" width="38%"/>
  <img src="https://github.com/NiiV3AU/YMU/assets/86131759/e98c1a92-0bff-45d2-a2a2-218fa32fa416" alt="YMU v1.0.0 SHA256 Tab" width="38%"/>
</div>

</details>

---

## 📦 Building from Source

<details>
<summary><b>Click to expand instructions for developers</b></summary>
  
### First things first — get the source

| [Download Source Code](https://github.com/NiiV3AU/YMU/archive/refs/heads/main.zip) |
| :--------------------------------------------------------------------------------: |

### Set up the environment

YMU uses [**uv**](https://docs.astral.sh/uv/) for Python and dependency management. From the project root, a single command installs the right Python (`3.12`), every runtime dependency, **and** the build toolchain (Nuitka, ruff, ty, pyrefly, and pytest live in the `dev` group):

```bash
uv sync --locked
```

Configure local git hooks to ensure commit and pre-commit checks run locally:

```bash
git config core.hooksPath .githooks
```

For reference, `uv sync` pulls in [PySide6](https://pypi.org/project/PySide6/), [requests](https://pypi.org/project/requests/), and [urllib3](https://pypi.org/project/urllib3/) as runtime dependencies, compiles the in-repo native C extension (`core.win32._ymu_inject` via `setup.py`), and installs [ruff](https://docs.astral.sh/ruff/), [ty](https://docs.astral.sh/ty/), [pyrefly](https://github.com/pyrefly-org/pyrefly), [pytest](https://docs.pytest.org/), and [Nuitka](https://pypi.org/project/Nuitka/) for checking, testing, and building.

> **Not using uv?** Dependencies and the native extension build config are declared in `pyproject.toml` and `setup.py`. With Visual Studio C++ Build Tools installed:
> `python -m venv .venv && .venv\Scripts\activate && pip install -e .` and `pip install nuitka` to build.

### Run from source

```bash
uv run python src/main.py
```

### Run the tests

```bash
uv run pytest -q
```

The tests run offscreen in a temporary data folder. They never touch your YMU settings and block outgoing network connections. The release workflow runs the same suite before it builds `YMU.exe`.

### Creating the Executable (.exe)

This project uses **Nuitka** to create a high-performance, compact executable. From the project root, run:

```bash
uv run python -m nuitka --onefile --python-flag=safe_path --onefile-tempdir-spec="{CACHE_DIR}/{COMPANY}/{PRODUCT}/{VERSION}" --standalone --enable-plugin=pyside6 --noinclude-setuptools-mode=nofollow --windows-icon-from-ico=src/assets/icons/ymu.ico --include-data-dir=src/assets=assets --include-data-dir=src/ui/styles=ui/styles --windows-console-mode=disable --assume-yes-for-downloads --company-name="YMU" --product-name="YMU" --file-version="1.2.1" --product-version="1.2.1" --output-dir=dist --output-filename=YMU.exe src/main.py
```

This creates `YMU.exe` in the `dist` folder.

**Command Breakdown:**

- **`--onefile`**: Bundles everything into a single `.exe` file.
- **`--standalone`**: Includes all required libraries and dependencies so no external Python environment is needed.
- **`--enable-plugin=pyside6`**: Optimizes the build for Qt/PySide6.
- **`--windows-console-mode=disable`**: Prevents the console window from opening in the background.
- **`--windows-icon-from-ico`**: Embeds the application icon into the executable.
- **`--include-data-dir`**: Bundles the application `assets` and UI stylesheets (`src/ui/styles`).
- **`--assume-yes-for-downloads`**: Lets Nuitka fetch its C toolchain non-interactively.

> **Local vs. Release Builds:** The official release build (see `.github/workflows/ymu_manual_release.yaml`) applies additional optimizations including link-time optimization (`--lto=yes`), DLL exclusions, and embedded version/copyright metadata. Because compiler LTO and embedded build timestamps yield different binary outputs, a locally built executable will not match the official release binary byte-for-byte, but the source code and build recipes are completely reproducible.

### Verifying Release Checksums

To verify the integrity of a downloaded release binary against the published `YMU.exe.sha256`:

```powershell
certutil -hashfile YMU.exe SHA256
```


</details>

---

## ⭐ Support the Project

> [!IMPORTANT]
> **Show your support by giving this repository a ⭐. Thanks <3!**

---

## Disclaimer

> [!WARNING]
> Use this project for educational purposes only and use it at your own risk.

> [!CAUTION]
> I am not liable or responsible for any direct or indirect consequences that may result from the use of YMU or YimMenu.

---

## Credits

| **Core & Vision** | [**@xesdoog**](https://github.com/xesdoog) (Early Development) |
| :---------------- | :------------------------------------------------------------- |
| **Localization**  | [**@TommyLam120**](https://github.com/TommyLam120) (zh_TW)     |
| **Menu**          | [**YimMenu**](https://yim.gta.menu/)                           |
| **Logo**          | [**Made with Figma**](https://figma.com)                       |
| **Icons**         | [**Lucide**](https://lucide.dev/)                              |
| **Font**          | [**Rubik**](https://fonts.google.com/specimen/Rubik)           |

---

## 📄 License

This project is licensed under the [PolyForm Shield License 1.0.0](LICENSE.md). Free for non-commercial and permitted use.

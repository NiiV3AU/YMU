import sys

from setuptools import Extension, setup

ext_modules: list[Extension] = []
if sys.platform == "win32":
    ext_modules.append(
        Extension(
            "core.win32._ymu_inject",
            sources=["native/_ymu_inject.c"],
            extra_compile_args=["/W4", "/utf-8"],
        )
    )

setup(ext_modules=ext_modules)

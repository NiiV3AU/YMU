import sys

from setuptools import Extension, setup

ext_modules: list[Extension] = []
if sys.platform == "win32":
    ext_modules.append(
        Extension(
            "core.win32._ymu_inject",
            sources=["native/_ymu_inject.c"],
            extra_compile_args=[
                "/W4",
                "/WX",
                "/std:c17",
                "/permissive-",
                "/sdl",
                "/guard:cf",
                "/utf-8",
                "/external:anglebrackets",
                "/external:W0",
                "/analyze",
                "/analyze:external-",
            ],
            extra_link_args=[
                "/GUARD:CF",
                "/DYNAMICBASE",
                "/NXCOMPAT",
            ],
        )
    )

setup(ext_modules=ext_modules)

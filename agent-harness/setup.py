#!/usr/bin/env python3
"""setup.py for cli-anything-script-extractor"""

from setuptools import setup, find_namespace_packages

with open("cli_anything/script_extractor/README.md", "r", encoding="utf-8") as fh:
    long_description = fh.read()

setup(
    name="cli-anything-script-extractor",
    version="1.0.0",
    author="Script Extractor Studio",
    author_email="",
    description="Headless agent-native CLI harness for Script Extractor Studio (Speech-To-Text-Ctranslate2_GPU).",
    long_description=long_description,
    long_description_content_type="text/markdown",
    packages=find_namespace_packages(include=["cli_anything.*"]),
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "Topic :: Multimedia :: Sound/Audio :: Speech",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
    ],
    
    python_requires=">=3.10",
    install_requires=[
        "click>=8.0.0",
        "prompt-toolkit>=3.0.0",
    ],
    extras_require={
        "dev": [
            "pytest>=7.0.0",
        ],
    },
    entry_points={
        "console_scripts": [
            "cli-anything-script-extractor=cli_anything.script_extractor.script_extractor_cli:main",
        ],
    },
    package_data={
        "cli_anything.script_extractor": ["skills/*.md"],
    },
    include_package_data=True,
    zip_safe=False,
)

"""
setup.py — Package configuration for sysmon
Allows installation via: pip install -e .
"""

from setuptools import setup, find_packages

setup(
    name="sysmon",
    version="1.0.0",
    description="A /proc-based Linux System Monitoring Tool",
    author="Systems Engineering Team",
    python_requires=">=3.8",
    packages=find_packages(),
    install_requires=[
        "colorama>=0.4.6",
    ],
    entry_points={
        "console_scripts": [
            "sysmon=main:main",
        ],
    },
    classifiers=[
        "Programming Language :: Python :: 3",
        "Operating System :: POSIX :: Linux",
        "Environment :: Console",
        "Topic :: System :: Monitoring",
    ],
)

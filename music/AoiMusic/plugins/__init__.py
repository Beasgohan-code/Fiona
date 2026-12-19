
#

import glob
import importlib
import logging
import os
import subprocess
import sys
from os.path import abspath, dirname, isfile, join

from config import EXTRA_PLUGINS, EXTRA_PLUGINS_FOLDER, EXTRA_PLUGINS_REPO
from AoiMusic import LOGGER

logger = LOGGER(__name__)


def _external_plugin_directory(root, folder):
    """Resolve the optional checkout below root, rejecting absolute/traversal paths."""
    root = os.path.realpath(root)
    folder = str(folder or "").strip()
    if not folder or os.path.isabs(folder):
        raise ValueError("EXTRA_PLUGINS_FOLDER must be a relative path")
    target = os.path.realpath(join(root, folder))
    if target == root or os.path.commonpath((root, target)) != root:
        raise ValueError("EXTRA_PLUGINS_FOLDER must stay inside the project root")
    return target


def _run_external_plugin_setup(args, *, timeout, operation):
    """Run optional plugin setup with a time limit and without leaking stderr."""
    try:
        result = subprocess.run(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.error("External plugin %s timed out after %ss.", operation, timeout)
        return False
    except OSError as exc:
        logger.error(
            "External plugin %s could not start (%s).", operation, type(exc).__name__
        )
        return False
    if result.returncode != 0:
        logger.error(
            "External plugin %s failed (exit code %s).", operation, result.returncode
        )
        return False
    return True


ROOT_DIR = abspath(join(dirname(__file__), "..", ".."))
extra_plugins_enabled = str(EXTRA_PLUGINS).lower() == "true"
try:
    EXTERNAL_REPO_PATH = _external_plugin_directory(ROOT_DIR, EXTRA_PLUGINS_FOLDER)
except ValueError as exc:
    EXTERNAL_REPO_PATH = join(ROOT_DIR, "_external_plugins_disabled")
    if extra_plugins_enabled:
        logger.error("External plugins disabled: %s", exc)
    extra_plugins_enabled = False

if extra_plugins_enabled:
    if not os.path.exists(EXTERNAL_REPO_PATH):
        if not EXTRA_PLUGINS_REPO:
            logger.error("External plugins enabled, but EXTRA_PLUGINS_REPO is empty.")
            extra_plugins_enabled = False
        elif not _run_external_plugin_setup(
            ["git", "clone", "--", EXTRA_PLUGINS_REPO, EXTERNAL_REPO_PATH],
            timeout=120,
            operation="clone",
        ):
            extra_plugins_enabled = False

    if extra_plugins_enabled and not os.path.isdir(EXTERNAL_REPO_PATH):
        logger.error("External plugins disabled: checkout path is not a directory.")
        extra_plugins_enabled = False

    if extra_plugins_enabled:
        # Import utilities from the checkout without moving or deleting local files.
        plugin_import_paths = [EXTERNAL_REPO_PATH]
        utils_path = join(EXTERNAL_REPO_PATH, "utils")
        if os.path.isdir(utils_path):
            plugin_import_paths.append(utils_path)
        legacy_utils = join(ROOT_DIR, "utils")
        if os.path.isdir(legacy_utils):
            plugin_import_paths.append(legacy_utils)
        inserted_paths = []
        for path in plugin_import_paths:
            if path not in sys.path:
                sys.path.append(path)
                inserted_paths.append(path)

        requirements_path = join(EXTERNAL_REPO_PATH, "requirements.txt")
        if os.path.isfile(requirements_path) and not _run_external_plugin_setup(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-input",
                "--disable-pip-version-check",
                "-r",
                requirements_path,
            ],
            timeout=300,
            operation="dependency installation",
        ):
            extra_plugins_enabled = False
            for path in inserted_paths:
                if path in sys.path:
                    sys.path.remove(path)


def __list_all_modules():
    main_repo_plugins_dir = dirname(__file__)
    work_dirs = [main_repo_plugins_dir]

    if extra_plugins_enabled:
        logger.info("Loading extra plugins...")
        work_dirs.append(join(EXTERNAL_REPO_PATH, "plugins"))

    all_modules = []

    for work_dir in work_dirs:
        mod_paths = glob.glob(join(work_dir, "*.py"))
        mod_paths += glob.glob(join(work_dir, "*/*.py"))

        modules = [
            (
                (
                    (f.replace(main_repo_plugins_dir, "AoiMusic.plugins")).replace(
                        EXTERNAL_REPO_PATH, EXTRA_PLUGINS_FOLDER
                    )
                ).replace(os.sep, ".")
            )[:-3]
            for f in mod_paths
            if isfile(f) and f.endswith(".py") and not f.endswith("__init__.py")
        ]
        all_modules.extend(modules)

    return all_modules


ALL_MODULES = sorted(__list_all_modules())
__all__ = ALL_MODULES + ["ALL_MODULES"]

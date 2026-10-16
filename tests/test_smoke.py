"""Test de fumée Phase 0 : le package est importable et la stack est la bonne."""

import pydantic

import a5


def test_package_exposes_version() -> None:
    assert isinstance(a5.__version__, str)


def test_adapters_subpackage_importable() -> None:
    import a5.adapters  # noqa: F401  (l'import suffit à prouver le sous-package)


def test_pydantic_major_version_is_2() -> None:
    assert int(pydantic.VERSION.split(".")[0]) == 2

"""ConfluencePolicyProvider space_keys + path collision (ADR-035)."""

from __future__ import annotations

from packages.common.providers.policy_source import ConfluencePolicyProvider
from packages.common.settings import ConfluenceConfig
import pytest


def _cfg(**kwargs: object) -> ConfluenceConfig:
    base = {
        "base_url": "https://example.atlassian.net/wiki",
        "username": "u",
        "api_token": "t",
        "page_ids": [],
        "ancestor_ids": [],
        "space_keys": [],
    }
    base.update(kwargs)
    return ConfluenceConfig(**base)  # type: ignore[arg-type]


def test_init_accepts_space_keys_only() -> None:
    provider = ConfluencePolicyProvider(_cfg(space_keys=["SC"]))
    assert provider._config.space_keys == ["SC"]


def test_init_rejects_empty_targets() -> None:
    with pytest.raises(ValueError, match="SPACE_KEYS"):
        ConfluencePolicyProvider(_cfg())


def test_seed_paths_preserved_and_space_collision_suffix() -> None:
    provider = ConfluencePolicyProvider(_cfg(space_keys=["SC"]))
    cat, slug, source = provider._path_for(
        page_id="1887175341",
        ancestor_id=None,
        space_key="SC",
        title="Annual Analysis",
    )
    assert cat == "escrow"
    assert source == "confluence/escrow/annual-analysis"

    _, _, source_a = provider._path_for(
        page_id="111",
        ancestor_id=None,
        space_key="SC",
        title="Overview",
    )
    assert source_a == "confluence/SC/overview"
    _, _, source_b = provider._path_for(
        page_id="222",
        ancestor_id=None,
        space_key="SC",
        title="Overview",
    )
    assert source_b == "confluence/SC/overview-222"

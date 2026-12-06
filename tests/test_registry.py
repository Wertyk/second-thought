from pathlib import Path
from shutil import copytree

import pytest
import yaml

from second_thought.infrastructure.registry.loader import RegistryValidationError, load_registry

DATA = Path(__file__).resolve().parents[1] / "data" / "registry"


@pytest.fixture
def registry_directory(tmp_path: Path) -> Path:
    return copytree(DATA, tmp_path / "registry")


@pytest.mark.parametrize(
    ("location", "value", "error"),
    [
        ("actions.ship_order.slots", ["missing"], "unknown attribute 'missing'"),
        (
            "attributes.delivery_address.depends_on",
            [{"attr": "missing", "kind": "hard", "on": "any"}],
            "unknown attribute 'missing'",
        ),
        (
            "verifications.lookup_crm.resolves",
            ["missing"],
            "unknown attribute 'missing'",
        ),
        ("attributes.home_city.allowed_purposes", ["missing"], "unknown purpose 'missing'"),
        ("attributes.marketing_consent.gates_purpose", "missing", "unknown purpose 'missing'"),
        ("actions.ship_order.purpose", "missing", "unknown purpose 'missing'"),
        ("actions.ship_order.verifications", ["missing"], "unknown verification 'missing'"),
        ("actions.ship_order.alternatives", ["missing"], "unknown action 'missing'"),
    ],
)
def test_registry_rejects_unknown_references(
    registry_directory: Path,
    location: str,
    value: object,
    error: str,
) -> None:
    filename, key, field = location.split(".")
    path = registry_directory / f"{filename}.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document[filename][key][field] = value
    path.write_text(yaml.safe_dump(document), encoding="utf-8")

    with pytest.raises(RegistryValidationError) as caught:
        load_registry(registry_directory)
    assert f"{filename}.yaml: {location}" in str(caught.value)
    assert error in str(caught.value)


@pytest.mark.parametrize("kind", ["hard", "soft"])
def test_only_hard_dependency_cycles_are_rejected(registry_directory: Path, kind: str) -> None:
    path = registry_directory / "attributes.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document["attributes"]["home_city"]["depends_on"] = [
        {"attr": "delivery_address", "kind": kind, "on": "any"}
    ]
    path.write_text(yaml.safe_dump(document), encoding="utf-8")

    if kind == "hard":
        with pytest.raises(
            RegistryValidationError, match=r"attributes\.yaml:.*\.depends_on:.*cycle"
        ) as caught:
            load_registry(registry_directory)
        assert "delivery_address" in str(caught.value)
        assert "home_city" in str(caught.value)
    else:
        assert (
            load_registry(registry_directory).attributes["home_city"].depends_on[0].kind == "soft"
        )


def test_registry_specs_match_the_customer_attributes_and_stakes() -> None:
    registry = load_registry(DATA)
    assert registry.version == 1
    assert len(registry.attributes) == 18
    dependants = {
        name: edge
        for name, spec in registry.attributes.items()
        for edge in spec.depends_on
        if edge.attr == "home_city"
    }
    assert set(dependants) == {"delivery_address", "nearest_branch", "timezone", "currency"}
    assert all(edge.kind == "hard" and edge.on == "any" for edge in dependants.values())
    assert dependants["currency"].condition == "country_change"

    loyalty = registry.attributes["loyalty_tier"]
    assert loyalty.half_life_days == 90
    assert loyalty.provenance_caps["self"] == 0.4
    assert loyalty.authoritative_roots == ("sor",)
    assert loyalty.domain.base_rates == {"bronze": 0.6, "silver": 0.3, "gold": 0.1}

    refund = registry.actions["issue_refund"]
    assert refund.slots == ("refund_destination",)
    assert refund.p_min == 0.97
    assert set(refund.require_root_kinds) == {"verify", "sor"}
    instant = registry.actions["refund.instant_no_photo"]
    assert instant.p_min == 0.9
    assert "lookup_loyalty" in instant.verifications
    assert instant.alternatives == ("refund.standard",)
    assert registry.actions["refund.standard"].slots == ()
    assert registry.actions["ship_order"].max_u == 0.15

    health = registry.attributes["health_condition"]
    assert not health.inference.allowed
    assert health.sensitivity == "special"
    assert health.allowed_purposes == ("support",)
    assert registry.attributes["marketing_consent"].gates_purpose == "marketing"


def test_verification_costs_source_priors_and_lexicons() -> None:
    registry = load_registry(DATA)
    assert {name: tool.cost for name, tool in registry.verifications.items()} == {
        "ask_customer": 1,
        "lookup_crm": 0.2,
        "lookup_loyalty": 0.2,
        "lookup_policy": 0.2,
        "lookup_bank": 0.2,
        "send_otp": 2,
        "penny_drop": 5,
        "handoff_human": 10,
    }
    assert registry.verifications["lookup_crm"].discriminates_if == "record_observed_after_claim"
    assert registry.verifications["lookup_loyalty"].resolves == ("loyalty_tier",)
    assert registry.verifications["lookup_policy"].resolves == ("return_window_days",)
    assert registry.verifications["send_otp"].upgrades_verification
    assert registry.verifications["penny_drop"].asynchronous
    assert {
        key: (source.alpha, source.beta) for key, source in registry.sources.items()
    }.items() >= {
        "customer/whatsapp/channel_match": (40, 3),
        "customer/email/none": (4.68, 5),
        "operator_relay": (19, 2),
        "summary_relay": (19, 2),
        "crm_sync_relay": (29, 2),
        "sor:crm": (15, 4),
        "sor:loyalty": (50, 2),
        "sor:policy": (50, 2),
        "verify:bank": (100, 2),
        "inference_rule": (6, 3),
    }.items()
    parameters = registry.parameters
    assert (parameters.w, parameters.stale_factor, parameters.cascade_max_depth) == (2, 0.3, 3)
    assert parameters.hedges == {"certain": 1, "probable": 0.75, "tentative": 0.4}
    assert {"diabetic", "T2D", "blood sugar", "metformin", "insulin"} <= set(
        registry.lexicons.categories["health.condition"]
    )
    assert "I think" in registry.lexicons.hedges["probable"]
    assert "VIP Gold" in registry.lexicons.normalisation["loyalty_tier"]["gold"]


def test_published_unverified_email_prior_matches_the_registry() -> None:
    source = "customer/email/none"
    prior = load_registry(DATA).sources[source]
    readme = (DATA.parents[1] / "README.md").read_text()
    assert f"`{source}`) is Beta({prior.alpha:g}, {prior.beta:g})" in readme

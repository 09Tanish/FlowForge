"""GET /node-types, which the workflow builder relies on."""

from httpx import AsyncClient
from jsonschema import Draft202012Validator

from flowforge_core.builtin import BUILTIN_TYPES


async def test_every_contract_is_listed_as_the_core_has_it(client: AsyncClient) -> None:
    response = await client.get("/api/v1/node-types")
    assert response.status_code == 200
    items = {(item["name"], item["version"]): item for item in response.json()["items"]}
    contracts = [t for name in BUILTIN_TYPES.names for t in BUILTIN_TYPES.versions(name).values()]
    assert len(items) == len(contracts)
    for contract in contracts:
        item = items[contract.name, contract.version]
        assert [port["name"] for port in item["inputs"]] == [port.name for port in contract.inputs]
        assert [port["name"] for port in item["outputs"]] == [p.name for p in contract.outputs]
        assert item["repeatable"] is contract.repeatable
        assert item["is_latest"] is (contract is BUILTIN_TYPES.latest(contract.name))
        assert item["description"], contract.name
        Draft202012Validator.check_schema(item["settings_schema"])


async def test_the_schema_of_the_settings_describes_the_form(client: AsyncClient) -> None:
    items = (await client.get("/api/v1/node-types")).json()["items"]
    condition = next(item for item in items if item["name"] == "core.condition")
    schema = condition["settings_schema"]
    assert schema["required"] == ["field", "operator"]
    assert "greater_than" in schema["properties"]["operator"]["enum"]
    assert schema["additionalProperties"] is False

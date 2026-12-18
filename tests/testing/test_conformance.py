"""The conformance suite's own inputs.

Each backend runs the suite in tests/backends/. These check what the suite
feeds them, where a mistake would make a check pass without testing anything.
"""

from metarelay.schemas import builtin_definitions
from metarelay.testing.conformance import BUILTIN_EXAMPLES


def test_every_builtin_example_goes_through_the_backends() -> None:
    # An empty parameter list skips the round-trip check instead of failing it.
    expected = [
        (definition.schema_id, version, payload)
        for definition in builtin_definitions()
        for version, payloads in sorted(definition.examples.items())
        for payload in payloads
    ]
    given = [
        (definition.schema_id, version, payload)
        for definition, version, payload in (param.values for param in BUILTIN_EXAMPLES)
    ]
    assert expected
    assert given == expected

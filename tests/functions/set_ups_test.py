import pytest

from src.functions.definitions.set_ups import SetUps
from tests.testutils import format_param, run_table_test

# g2 (Bob) gets 😂😂 → Alice set it up: worth 2.0, 2 laughs
# g4 (Carol) gets ❤️ but Carol texted right before: nobody, or Bob (g2) walking back
# g6 is Alice's inline reply to her own g1: no set-up; ❓ counts 0 anyway


@pytest.mark.parametrize(
    "csv,fn_args,expected_result",
    [
        (
            "basic",
            [],
            {
                "Names": ["Alice", "Bob", "Carol"],
                "Set-ups": [1, 0, 0],
                "Set-up value": [2.0, 0.0, 0.0],
                "Laughs set up": [2, 0, 0],
                "Messages sent": [2, 2, 2],
                "Set-up value per 100 messages": [100.0, 0.0, 0.0],
            },
        ),
        (
            "basic",
            ["--set-up-self", "last_other"],
            {
                "Names": ["Alice", "Bob", "Carol"],
                "Set-ups": [1, 1, 0],
                "Set-up value": [2.0, 0.25, 0.0],
                "Laughs set up": [2, 0, 0],
                "Messages sent": [2, 2, 2],
                "Set-up value per 100 messages": [100.0, 12.5, 0.0],
            },
        ),
        (
            "basic",
            ["--set-up-self", "last_other", "--set-up-minutes", "0.5"],
            {
                "Names": ["Alice", "Bob", "Carol"],
                "Set-ups": [0, 0, 0],
                "Set-up value": [0.0, 0.0, 0.0],
                "Laughs set up": [0, 0, 0],
                "Messages sent": [2, 2, 2],
                "Set-up value per 100 messages": [0.0, 0.0, 0.0],
            },
        ),
    ],
    ids=format_param,
)
def test_table(csv, fn_args, expected_result):
    run_table_test(SetUps(), "set_ups", csv, fn_args, expected_result)

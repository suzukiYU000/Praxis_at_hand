from __future__ import annotations

import asyncio

from praxis.smoke import simulate_mobile_signals


def test_simulated_mobile_signals_fire_expected_events() -> None:
    result = asyncio.run(simulate_mobile_signals())

    assert result["status"] == "ok"
    assert "registered action" in result["verified"]
    assert {"move", "click", "scroll", "hotkey", "edit_text"} <= {
        event[0] for event in result["backend_events"]
    }

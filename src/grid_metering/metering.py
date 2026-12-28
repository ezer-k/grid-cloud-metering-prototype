"""Modeled power/cooling. Explicit constants, always labeled modeled.

v1 has no power meter on the node, so energy is estimated from measured
wall time and CPU time. It is NEVER presented as measured: every event
carries metrics.power_source = "modeled" plus the constants used.
"""
IDLE_POWER_W = 15.0          # node draw at idle
DYNAMIC_W_PER_CORE = 25.0    # extra draw per busy core
COOLING_OVERHEAD = 0.40      # cooling energy as fraction of IT energy


def modeled_energy(wall_seconds: float, cpu_seconds: float) -> dict:
    it_wh = (IDLE_POWER_W * wall_seconds
             + DYNAMIC_W_PER_CORE * cpu_seconds) / 3600.0
    cooling_wh = it_wh * COOLING_OVERHEAD
    return {
        "power_source": "modeled",
        "power_model": {
            "idle_w": IDLE_POWER_W,
            "dynamic_w_per_core": DYNAMIC_W_PER_CORE,
            "cooling_overhead": COOLING_OVERHEAD,
        },
        "it_energy_wh": round(it_wh, 6),
        "cooling_energy_wh": round(cooling_wh, 6),
        "total_energy_wh": round(it_wh + cooling_wh, 6),
    }

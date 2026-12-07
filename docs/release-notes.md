# HAEO Dispatch Controller - solar-shoulder load balancing

Adds a visible **Solar shoulder** state for planned export with near-zero Solis battery power and no material Tesla discharge. Solis uses hardware Self-use to cover actual load shortfalls while Tesla retains its HAEO setpoint, including charging. This takes priority over Hold for solar-surplus plans. Material battery export retains explicit battery setpoints.

- Dispatch mode and status identify Solar shoulder and Solis auto (load balancing).
- New Dispatch decision reason sensor explains the selection. Status attributes expose selected mode, requested control, actual Solis switch feedback and Shadow/live state.
- Hysteresis: enter within +/-80 W Solis and at most 80 W Tesla discharge; retain up to 160 W. Export uses existing grid deadband/hysteresis settings.
- No maximum-discharge requests, export-limit writes or independent HA grid feedback loop. No extra mappings or Solis polling changes.
- Autonomous Solis operation can change its SoC from the planned trajectory and cannot prevent imports when discharge is unavailable.
- Stop/fallback policies, actuator limits, input freshness and missing-telemetry handling are retained and tested.

Update through HACS and restart Home Assistant. Dispatch starts disabled: inspect Shadow mode and enable it when ready. Tests use simulated entities; no production hardware was modified.
